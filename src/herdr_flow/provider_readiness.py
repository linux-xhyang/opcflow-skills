from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
import time
from typing import Callable, Mapping

from .agent_launcher import (
    ProviderLaunchProfile,
    ProviderLauncher,
    TraeExecutionPolicy,
)
from .canonical import JsonValue
from .digests import canonical_sha256
from .herdr_adapter import HerdrAdapter, HerdrAdapterError, TerminalFacts
from .herdr_live_core import IsolatedCoreHarness
from .provider_live_qualification import (
    QualificationWorkspaceLease,
    TraeLiveProbeAdapter,
)


READINESS_PROBE_VERSION = "herdr-flow.trae-readiness-probe@2"
_TRAE_OSC_APP_ID = "traecli"
_CASE_NAMES = (
    "granular-attempt",
    "granular-repository",
    "readonly-attempt",
)
_TERMINAL_STATES = {"done", "ended", "exited", "finished"}
_PUBLIC_REASON_CODES = {
    "ready",
    "terminal_exited_before_ready",
    "readiness_timeout",
    "readiness_observation_failed",
    "readiness_fact_invalid",
    "protocol_invalid",
    "invalid_identifier",
    "launch_unavailable",
    "terminal_lost",
}
_PUBLIC_STATUSES = {"idle", "working", "done", "error", "waiting", "blocked"}
_PUBLIC_TERMINAL_STATES = _TERMINAL_STATES | {"running", "lost"}
_PUBLIC_INTERRUPT_OUTCOMES = {
    "sent",
    "not_running",
    "timeout",
    "protocol_invalid",
    "terminal_lost",
}


class ProviderReadinessError(RuntimeError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class ReadinessCase:
    name: str
    cwd_kind: str
    permission_shape: str
    working_directory: Path
    argv: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.name not in _CASE_NAMES:
            raise ValueError("readiness case name is unsupported")
        if self.cwd_kind not in {"attempt", "repository"}:
            raise ValueError("readiness cwd kind is unsupported")
        if self.permission_shape not in {"granular", "read-only"}:
            raise ValueError("readiness permission shape is unsupported")
        if not self.working_directory.is_absolute() or not self.argv:
            raise ValueError("readiness launch inputs are incomplete")


@dataclass(frozen=True, slots=True)
class ReadinessCaseResult:
    name: str
    cwd_kind: str
    permission_shape: str
    ready: bool
    reason_code: str
    reported: bool
    status: str | None
    app: str | None
    terminal_state: str | None
    exit_code: int | None
    interrupt_outcome: str | None
    killed: bool
    terminal_stopped: bool
    command_digest: str
    terminal_address: str | None = field(default=None, repr=False, compare=False)

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": READINESS_PROBE_VERSION + ".case",
            "name": self.name,
            "cwd_kind": self.cwd_kind,
            "permission_shape": self.permission_shape,
            "ready": self.ready,
            "reason_code": (
                self.reason_code
                if self.reason_code in _PUBLIC_REASON_CODES
                else "readiness_fact_invalid"
            ),
            "reported": self.reported,
            "status": self.status if self.status in _PUBLIC_STATUSES else None,
            "app": (
                _TRAE_OSC_APP_ID if self.app == _TRAE_OSC_APP_ID else None
            ),
            "terminal_state": (
                self.terminal_state
                if self.terminal_state in _PUBLIC_TERMINAL_STATES
                else "unknown"
            ),
            "exit_code": self.exit_code,
            "interrupt_outcome": (
                self.interrupt_outcome
                if self.interrupt_outcome is None
                or self.interrupt_outcome in _PUBLIC_INTERRUPT_OUTCOMES
                else "unknown"
            ),
            "killed": self.killed,
            "terminal_stopped": self.terminal_stopped,
            "command_digest": self.command_digest,
        }


@dataclass(frozen=True, slots=True)
class ReadinessProbeReport:
    cases: tuple[ReadinessCaseResult, ...]
    diagnosis: str
    isolated_core: bool
    synthetic_repository: bool
    teardown_complete: bool

    @property
    def status(self) -> str:
        exact_matrix = tuple(case.name for case in self.cases) == _CASE_NAMES
        current = self.cases[0] if exact_matrix else None
        return (
            "ready"
            if current is not None
            and current.ready
            and self.diagnosis == "current_shape_ready"
            and self.teardown_complete
            and all(case.terminal_stopped for case in self.cases)
            else "not_ready"
        )

    def to_record(self) -> dict[str, JsonValue]:
        exact_matrix = tuple(case.name for case in self.cases) == _CASE_NAMES
        diagnosis = (
            self.diagnosis
            if self.teardown_complete
            and exact_matrix
            and all(case.terminal_stopped for case in self.cases)
            else "readiness_probe_incomplete"
        )
        return {
            "schema": READINESS_PROBE_VERSION,
            "status": self.status,
            "reason_code": None if self.status == "ready" else diagnosis,
            "diagnosis": diagnosis,
            "cases": [case.to_record() for case in self.cases],
            "setup": {
                "isolated_core": self.isolated_core,
                "synthetic_repository": self.synthetic_repository,
            },
            "teardown": {"complete": self.teardown_complete},
        }


@dataclass(frozen=True, slots=True)
class TraeReadinessProbeSpec:
    hc_executable: Path
    profile: ProviderLaunchProfile
    trae_home: Path
    workspace_root: Path
    timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if self.profile.provider != "traex":
            raise ValueError("readiness probe supports only TRAE")
        if self.profile.permission_profile != "analyzer-read-only":
            raise ValueError("readiness probe requires the least-privilege Analyzer")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or self.timeout_seconds <= 0
            or self.timeout_seconds > 60
        ):
            raise ValueError("readiness timeout must be within 60 seconds")
        if not self.workspace_root.is_absolute() or self.workspace_root.is_symlink():
            raise ValueError("readiness workspace must be absolute and non-symlink")


class TraeReadinessProbe:
    def __init__(self, spec: TraeReadinessProbeSpec) -> None:
        self.spec = spec

    def provider_environment(self) -> dict[str, str]:
        import os

        inherited = dict(os.environ)
        inherited["TRAE_HOME"] = str(self.spec.trae_home.resolve(strict=True))
        return ProviderLauncher.filter_environment(self.spec.profile, inherited)

    def build_cases(
        self, *, repository: Path, attempt: Path
    ) -> tuple[ReadinessCase, ...]:
        repository = Path(repository).resolve(strict=True)
        attempt = Path(attempt).resolve(strict=True)
        current_policy = TraeExecutionPolicy.for_paths(
            role="analyzer",
            working_directory=attempt,
            source_roots=(repository,),
            writable_roots=(attempt,),
        )
        repository_policy = TraeExecutionPolicy(
            role=current_policy.role,
            source_roots=current_policy.source_roots,
            permission_profile=current_policy.permission_profile,
            working_directory=repository,
            filesystem=(
                (":minimal", "read"),
                (str(attempt), "write"),
                (str(repository), "read"),
            ),
        )
        return (
            ReadinessCase(
                name="granular-attempt",
                cwd_kind="attempt",
                permission_shape="granular",
                working_directory=attempt,
                argv=ProviderLauncher.build_trae_argv(
                    self.spec.profile,
                    working_directory=attempt,
                    writable_roots=(attempt,),
                    execution_policy=current_policy,
                ),
            ),
            ReadinessCase(
                name="granular-repository",
                cwd_kind="repository",
                permission_shape="granular",
                working_directory=repository,
                argv=ProviderLauncher.build_trae_argv(
                    self.spec.profile,
                    working_directory=repository,
                    writable_roots=(attempt,),
                    execution_policy=repository_policy,
                ),
            ),
            ReadinessCase(
                name="readonly-attempt",
                cwd_kind="attempt",
                permission_shape="read-only",
                working_directory=attempt,
                argv=ProviderLauncher.build_trae_readiness_argv(
                    self.spec.profile,
                    working_directory=attempt,
                ),
            ),
        )

    def observe_case(
        self,
        adapter: HerdrAdapter,
        case: ReadinessCase,
        *,
        environment: Mapping[str, str],
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> ReadinessCaseResult:
        terminal = adapter.run_program(
            argv=case.argv,
            cwd=case.working_directory,
            name="hf-ready-" + case.name.removeprefix("granular-").replace(
                "readonly-", "ro-"
            ),
            parent=None,
            labels={"probe": "readiness", "variant": case.name},
            environment=environment,
        )
        deadline = clock() + self.spec.timeout_seconds
        observation_failed = False
        try:
            while (
                not terminal.reported
                and terminal.exit_code is None
                and terminal.state not in _TERMINAL_STATES
                and clock() < deadline
            ):
                sleeper(0.1)
                terminal = adapter.get_terminal(terminal.address)
        except Exception:
            observation_failed = True

        observed = terminal
        status_facts = observed.status_facts
        ready = (
            observed.reported
            and observed.status in _PUBLIC_STATUSES
            and status_facts is not None
            and status_facts.state == observed.status
            and status_facts.app == _TRAE_OSC_APP_ID
        )
        if observation_failed:
            reason_code = "readiness_observation_failed"
        elif ready:
            reason_code = "ready"
        elif observed.reported:
            reason_code = "readiness_fact_invalid"
        elif observed.exit_code is not None or observed.state in _TERMINAL_STATES:
            reason_code = "terminal_exited_before_ready"
        else:
            reason_code = "readiness_timeout"

        interrupt_outcome, killed, terminal_stopped, _ = self._stop_terminal(
            adapter,
            observed.address,
            initial=observed,
        )
        return ReadinessCaseResult(
            name=case.name,
            cwd_kind=case.cwd_kind,
            permission_shape=case.permission_shape,
            ready=ready,
            reason_code=reason_code,
            reported=observed.reported,
            status=observed.status,
            app=status_facts.app if status_facts is not None else None,
            terminal_state=observed.state,
            exit_code=observed.exit_code,
            interrupt_outcome=interrupt_outcome,
            killed=killed,
            terminal_stopped=terminal_stopped,
            command_digest=self._command_digest(case),
            terminal_address=observed.address,
        )

    @staticmethod
    def _stop_terminal(
        adapter: HerdrAdapter,
        address: str,
        *,
        initial: TerminalFacts | None,
    ) -> tuple[str | None, bool, bool, TerminalFacts | None]:
        final = initial
        if final is not None and (
            final.exit_code is not None or final.state in _TERMINAL_STATES
        ):
            return None, False, True, final

        interrupt_outcome: str | None = None
        try:
            interrupted = adapter.interrupt_terminal(address, timeout=2.0)
            interrupt_outcome = interrupted.outcome
        except Exception as error:
            interrupt_outcome = getattr(error, "reason_code", "unknown")
        try:
            final = adapter.get_terminal(address)
        except Exception:
            pass
        if final is not None and (
            final.exit_code is not None or final.state in _TERMINAL_STATES
        ):
            return interrupt_outcome, False, True, final

        killed = False
        try:
            final = adapter.kill_terminal(address)
            killed = True
        except Exception:
            pass
        terminal_stopped = final is not None and (
            final.exit_code is not None or final.state in _TERMINAL_STATES
        )
        return interrupt_outcome, killed, terminal_stopped, final

    @staticmethod
    def _command_digest(case: ReadinessCase) -> str:
        return str(
            canonical_sha256(
                {
                    "schema": READINESS_PROBE_VERSION + ".command",
                    "argv": list(case.argv),
                }
            )
        )

    def _error_result(
        self, case: ReadinessCase, error: Exception
    ) -> ReadinessCaseResult:
        reason_code = getattr(error, "reason_code", "readiness_observation_failed")
        if reason_code not in _PUBLIC_REASON_CODES:
            reason_code = "readiness_observation_failed"
        facts = error.facts if isinstance(error, HerdrAdapterError) else {}
        address = facts.get("address")
        if not isinstance(address, str) or not address or any(
            marker in address for marker in ("\x00", "\n", "\r")
        ):
            address = None
        return ReadinessCaseResult(
            name=case.name,
            cwd_kind=case.cwd_kind,
            permission_shape=case.permission_shape,
            ready=False,
            reason_code=reason_code,
            reported=False,
            status=None,
            app=None,
            terminal_state=None,
            exit_code=None,
            interrupt_outcome=None,
            killed=False,
            terminal_stopped=False,
            command_digest=self._command_digest(case),
            terminal_address=address,
        )

    def _retry_cleanup(
        self,
        adapter: HerdrAdapter,
        case: ReadinessCase,
        result: ReadinessCaseResult,
    ) -> ReadinessCaseResult:
        if result.terminal_stopped:
            return result
        initial: TerminalFacts | None = None
        if result.terminal_address is None:
            try:
                initial = adapter.resolve_terminal(
                    {"probe": "readiness", "variant": case.name}
                )
            except HerdrAdapterError as error:
                if error.reason_code == "terminal_lost":
                    return replace(
                        result,
                        terminal_state="lost",
                        terminal_stopped=True,
                    )
                return result
            except Exception:
                return result
            result = replace(result, terminal_address=initial.address)
        outcome, killed, stopped, final = self._stop_terminal(
            adapter,
            result.terminal_address,
            initial=initial,
        )
        return replace(
            result,
            terminal_state=final.state if final is not None else result.terminal_state,
            exit_code=final.exit_code if final is not None else result.exit_code,
            interrupt_outcome=outcome,
            killed=result.killed or killed,
            terminal_stopped=stopped,
        )

    def run(self) -> ReadinessProbeReport:
        harness = IsolatedCoreHarness(self.spec.hc_executable)
        workspace = QualificationWorkspaceLease(self.spec.workspace_root)
        core_started = False
        repository_prepared = False
        workspace_acquired = False
        workspace_clean = False
        results: list[ReadinessCaseResult] = []
        try:
            workspace.acquire()
            workspace_acquired = True
            TraeLiveProbeAdapter._prepare_repository(
                workspace.repository, committer_candidate=False
            )
            repository_prepared = True
            harness.start()
            core_started = True
            cases = self.build_cases(
                repository=workspace.repository,
                attempt=workspace.attempt,
            )
            environment = self.provider_environment()
            for case in cases:
                result: ReadinessCaseResult | None = None
                try:
                    with harness.connect() as connection:
                        adapter = HerdrAdapter.open(connection)
                        try:
                            result = self.observe_case(
                                adapter,
                                case,
                                environment=environment,
                            )
                        except Exception as error:
                            result = self._error_result(case, error)
                        result = self._retry_cleanup(adapter, case, result)
                except Exception as error:
                    if result is None:
                        result = self._error_result(case, error)
                if not result.terminal_stopped:
                    try:
                        with harness.connect() as cleanup_connection:
                            result = self._retry_cleanup(
                                HerdrAdapter.open(cleanup_connection), case, result
                            )
                    except Exception:
                        pass
                results.append(result)
        except Exception as error:
            raise ProviderReadinessError(
                getattr(error, "reason_code", "readiness_probe_unavailable"),
                "TRAE readiness probe could not complete setup",
            ) from error
        finally:
            try:
                if core_started or harness.root.exists():
                    harness.stop()
            finally:
                workspace.release()
                workspace_clean = (
                    workspace_acquired
                    and not workspace.repository.exists()
                    and not workspace.attempt.exists()
                )
        teardown_complete = all(
            (
                harness.teardown.holder_stopped,
                harness.teardown.socket_removed,
                harness.teardown.root_removed,
                workspace_clean,
            )
        )
        diagnosis = self.diagnose(tuple(results))
        if not teardown_complete:
            diagnosis = "readiness_probe_incomplete"
        return ReadinessProbeReport(
            cases=tuple(results),
            diagnosis=diagnosis,
            isolated_core=core_started,
            synthetic_repository=repository_prepared,
            teardown_complete=teardown_complete,
        )

    @staticmethod
    def diagnose(results: tuple[ReadinessCaseResult, ...]) -> str:
        if (
            tuple(result.name for result in results) != _CASE_NAMES
            or not all(result.terminal_stopped for result in results)
        ):
            return "readiness_probe_incomplete"
        current, repository, readonly = results
        if current.ready:
            return "current_shape_ready"
        if repository.ready and readonly.ready:
            return "multiple_launch_deltas"
        if repository.ready:
            return "attempt_cwd_incompatible"
        if readonly.ready:
            return "granular_permissions_incompatible"
        return "herdr_readiness_unavailable"
