from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import secrets
import shutil
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
import sys

from .agent_launcher import ProviderLaunchError, ProviderLauncher
from .commands import (
    diagnose_payload,
    inspect_payload,
    status_payload,
    submit_cancel,
    submit_resolution,
)
from .control import consume_control
from .configuration import (
    ConfigurationError,
    CONFIGURATION_DOCTOR_VERSION,
    configuration_doctor_payload,
    load_configuration,
    resolve_project,
)
from .identities import ExitCode
from .digests import Sha256Digest
from .deployment import (
    DeploymentError,
    DeploymentManager,
    DeploymentPaths,
    DeploymentRequest,
)
from .version import version_payload
from .run_store import RunBusyError, RunNotFoundError, RunStore, RunStoreError
from .runtime import (
    ForegroundCoordinator,
    ForegroundSignals,
    ImmediateCoordinatorExit,
    StopController,
)
from .provider_qualification_catalog import (
    qualify_configured_trae_profiles,
    qualification_doctor_payload,
)
from .provider_readiness import READINESS_PROBE_VERSION
from .project_qualification import (
    PROJECT_QUALIFICATION_CASE_CATALOG_VERSION,
    PROJECT_QUALIFICATION_CATALOG_VERSION,
    ProjectCapabilitySelection,
    ProjectCertificationStore,
    ProjectQualificationError,
    project_structure_doctor,
    qualify_project_structure,
)
from .workspace import WorkspaceSafetyError


_PUBLIC_READINESS_ERROR_CODES = frozenset(
    {
        "launch_context_invalid",
        "provider_capability_forbidden",
        "provider_manual_only",
        "provider_readiness_profile_not_found",
        "provider_unavailable",
        "provider_workspace_untrusted",
        "readiness_probe_unavailable",
    }
)


def _sha256_digest_argument(value: str) -> str:
    try:
        return str(Sha256Digest.parse(value))
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            f"invalid SHA-256 digest: {error}"
        ) from error


def _public_reason_code(error: Exception, fallback: str) -> str:
    value = getattr(error, "reason_code", fallback)
    if isinstance(value, str) and value in _PUBLIC_READINESS_ERROR_CODES:
        return value
    return fallback


def _public_profile_filter(value: str | None) -> bool:
    return value is None or (
        1 <= len(value) <= 64
        and value[0].isalnum()
        and value[0].islower()
        and all(
            character.islower()
            or character.isdigit()
            or character in {"-", "_", "."}
            for character in value
        )
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="herdr-flow")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command")
    doctor = commands.add_parser("doctor")
    doctor_commands = doctor.add_subparsers(dest="doctor_command")
    config = doctor_commands.add_parser("config")
    config.add_argument("--project", required=True)
    config.add_argument("--portable-root", type=Path, required=True)
    config.add_argument("--local-root", type=Path, required=True)
    config.add_argument("--cwd", type=Path)
    config.add_argument("--json", action="store_true")
    providers = doctor_commands.add_parser("providers")
    providers.add_argument("--launch-context", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--launch-context-digest", help=argparse.SUPPRESS)
    providers.add_argument("--provider")
    providers.add_argument("--profile")
    provider_live_mode = providers.add_mutually_exclusive_group()
    provider_live_mode.add_argument("--qualify", action="store_true")
    provider_live_mode.add_argument(
        "--readiness",
        action="store_true",
        help="launch a prompt-free real TRAE TUI compatibility matrix",
    )
    providers.add_argument("--portable-root", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--local-root", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--template-root", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--certification-root", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--hc", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--trae-home", type=Path, help=argparse.SUPPRESS)
    providers.add_argument("--json", action="store_true")
    projects = doctor_commands.add_parser("projects")
    projects.add_argument("--project", required=True)
    projects.add_argument("--qualify", choices=("structural",))
    projects.add_argument("--portable-root", type=Path)
    projects.add_argument("--local-root", type=Path)
    projects.add_argument("--cwd", type=Path)
    projects.add_argument(
        "--require-build",
        action="append",
        default=[],
    )
    projects.add_argument("--require-device", action="append", default=[])
    projects.add_argument("--certification-root", type=Path, help=argparse.SUPPRESS)
    projects.add_argument("--json", action="store_true")
    agent = commands.add_parser("agent")
    agent_commands = agent.add_subparsers(dest="agent_command")
    launch = agent_commands.add_parser("launch")
    launch.add_argument("--role", required=True)
    start = commands.add_parser("start")
    start.add_argument("workflow")
    start.add_argument("--project", required=True)
    start.add_argument("--cwd", type=Path, required=True)
    start_input = start.add_mutually_exclusive_group(required=True)
    start_input.add_argument("--description")
    start_input.add_argument("--request", type=Path)
    start.add_argument("--json", action="store_true")
    status = commands.add_parser("status")
    status.add_argument("run_id")
    status.add_argument("--live", action="store_true")
    status.add_argument("--json", action="store_true")
    inspect = commands.add_parser("inspect")
    inspect.add_argument("run_id")
    inspect.add_argument("--stage")
    inspect.add_argument("--attempt", type=int)
    inspect.add_argument("--journal", action="store_true")
    inspect.add_argument("--operations", action="store_true")
    inspect.add_argument("--artifact")
    inspect.add_argument("--json", action="store_true")
    cancel = commands.add_parser("cancel")
    cancel.add_argument("run_id")
    cancel.add_argument("--reason")
    cancel.add_argument("--wait", action="store_true")
    cancel.add_argument("--json", action="store_true")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("run_id")
    resolve.add_argument("--event", type=int, required=True)
    resolve.add_argument(
        "--state-digest",
        type=_sha256_digest_argument,
        required=True,
    )
    resolve.add_argument(
        "--type",
        dest="resolution_type",
        choices=(
            "retry-attempt",
            "workspace-reconciled",
            "external-state-restored",
            "replace-provider",
            "provide-input",
            "abort",
        ),
        required=True,
    )
    resolve.add_argument("--input", type=Path)
    resolve.add_argument("--json", action="store_true")
    resume = commands.add_parser("resume")
    resume.add_argument("run_id")
    resume.add_argument("--json", action="store_true")
    diagnose = commands.add_parser("diagnose")
    diagnose.add_argument("run_id")
    diagnose.add_argument("--json", action="store_true")
    deploy = commands.add_parser("deploy")
    deploy_commands = deploy.add_subparsers(dest="deploy_command", required=True)
    deploy_apply = deploy_commands.add_parser("apply")
    deploy_apply.add_argument("--repository", type=Path, required=True)
    deploy_apply.add_argument("--dry-run", action="store_true")
    deploy_apply.add_argument("--allow-dirty", action="store_true")
    deploy_apply.add_argument("--json", action="store_true")
    deploy_rollback = deploy_commands.add_parser("rollback")
    deploy_rollback.add_argument("target")
    deploy_rollback.add_argument("--unattended", action="store_true")
    deploy_rollback.add_argument("--json", action="store_true")
    deploy_recover = deploy_commands.add_parser("recover")
    deploy_recover.add_argument("operation_id")
    recovery_mode = deploy_recover.add_mutually_exclusive_group(required=True)
    recovery_mode.add_argument("--complete", action="store_true")
    recovery_mode.add_argument("--rollback", action="store_true")
    deploy_recover.add_argument("--json", action="store_true")
    deploy_doctor = deploy_commands.add_parser("doctor")
    deploy_doctor.add_argument("--json", action="store_true")
    deploy_diagnose = deploy_commands.add_parser("diagnose")
    deploy_diagnose.add_argument("operation_id")
    deploy_diagnose.add_argument("--json", action="store_true")
    deploy_support = deploy_commands.add_parser("support-bundle")
    deploy_support.add_argument("output", type=Path)
    deploy_support.add_argument("--json", action="store_true")
    deploy_gc = deploy_commands.add_parser("gc")
    deploy_gc.add_argument("--apply-plan")
    deploy_gc.add_argument("--json", action="store_true")
    return parser


def _main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.version:
        if arguments.command is not None or not arguments.json:
            parser.error("--version requires --json and no command")
        print(json.dumps(version_payload(), sort_keys=True, separators=(",", ":")))
        return int(ExitCode.SUCCESS)

    if arguments.command == "deploy":
        manager = DeploymentManager()
        paths = DeploymentPaths.from_environment()
        if arguments.deploy_command == "apply":
            result = manager.deploy(
                DeploymentRequest(
                    repository=arguments.repository,
                    paths=paths,
                    dry_run=arguments.dry_run,
                    allow_dirty=arguments.allow_dirty,
                )
            )
            payload = {
                "schema": result.schema,
                "status": result.status,
                "operation_id": result.operation_id,
                "release_id": result.release_id,
                "receipt": (
                    result.receipt.name if result.operation_id is not None else None
                ),
                "manual_core_reload_required": result.manual_core_reload_required,
            }
        elif arguments.deploy_command == "rollback":
            result = manager.rollback(
                paths=paths,
                target=arguments.target,
                unattended=arguments.unattended,
            )
            payload = {
                "schema": result.schema,
                "status": result.status,
                "operation_id": result.operation_id,
                "release_id": result.release_id,
                "receipt": result.receipt.name,
                "manual_core_reload_required": result.manual_core_reload_required,
            }
        elif arguments.deploy_command == "recover":
            result = manager.recover(
                paths=paths,
                operation_id=arguments.operation_id,
                mode="complete" if arguments.complete else "rollback",
            )
            payload = {
                "schema": result.schema,
                "status": result.status,
                "operation_id": result.operation_id,
                "release_id": result.release_id,
                "receipt": result.receipt.name,
                "manual_core_reload_required": result.manual_core_reload_required,
            }
        elif arguments.deploy_command == "doctor":
            payload = manager.doctor(paths=paths)
        elif arguments.deploy_command == "diagnose":
            payload = manager.diagnose(
                paths=paths, operation_id=arguments.operation_id
            )
        elif arguments.deploy_command == "support-bundle":
            payload = manager.create_support_bundle(
                paths=paths, output=arguments.output
            )
        elif arguments.deploy_command == "gc":
            payload = (
                manager.gc_apply(paths=paths, plan_digest=arguments.apply_plan)
                if arguments.apply_plan is not None
                else manager.gc_plan(paths=paths)
            )
        else:
            raise AssertionError("unknown deployment command")
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            print(
                f"deployment status={payload.get('status', 'ok')} "
                f"release={payload.get('release_id', 'none')}"
            )
        return int(ExitCode.SUCCESS)

    if arguments.command == "doctor" and arguments.doctor_command == "config":
        if not arguments.json:
            parser.error("doctor config currently requires --json")
        try:
            catalog = load_configuration(
                portable_root=arguments.portable_root,
                local_root=arguments.local_root,
            )
            project = resolve_project(
                catalog,
                project=arguments.project,
                cwd_override=arguments.cwd,
            )
            payload = configuration_doctor_payload(catalog, project)
            exit_code = ExitCode.SUCCESS
        except ConfigurationError as exc:
            payload = {
                "schema": CONFIGURATION_DOCTOR_VERSION,
                "status": "not_ready",
                "reason_code": exc.reason_code,
            }
            exit_code = ExitCode.READINESS
        print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        return int(exit_code)

    if arguments.command == "doctor" and arguments.doctor_command == "projects":
        if not arguments.json:
            parser.error("doctor projects currently requires --json")
        try:
            release_root = _qualification_release_root()
            portable_root = (
                arguments.portable_root
                or release_root / "config" / "herdr-flow"
            )
            local_root = arguments.local_root or _user_root(
                "XDG_CONFIG_HOME", ".config"
            ) / "herdr-flow"
            certification_root = arguments.certification_root or _user_root(
                "XDG_STATE_HOME", ".local/state"
            ) / "herdr-flow" / "project-certifications"
            catalog = load_configuration(
                portable_root=portable_root,
                local_root=local_root,
            )
            project = resolve_project(
                catalog,
                project=arguments.project,
                cwd_override=arguments.cwd,
            )
            store = ProjectCertificationStore(certification_root)
            selection = ProjectCapabilitySelection(
                required_builds=tuple(arguments.require_build),
                required_devices=tuple(arguments.require_device),
            )
            if arguments.qualify == "structural":
                payload = qualify_project_structure(
                    project,
                    store=store,
                    case_catalog_version=PROJECT_QUALIFICATION_CASE_CATALOG_VERSION,
                    selection=selection,
                )
            else:
                payload = project_structure_doctor(
                    project,
                    store=store,
                    case_catalog_version=PROJECT_QUALIFICATION_CASE_CATALOG_VERSION,
                    selection=selection,
                )
            exit_code = (
                ExitCode.SUCCESS
                if payload["status"] == "ready"
                else ExitCode.READINESS
            )
        except (ConfigurationError, WorkspaceSafetyError, ProjectQualificationError) as exc:
            payload = {
                "schema": PROJECT_QUALIFICATION_CATALOG_VERSION,
                "status": "not_ready",
                "reason_code": getattr(
                    exc, "reason_code", "project_qualification_unavailable"
                ),
                "counts": {"total": 1, "passed": 0, "failed": 1},
                "capabilities": [],
            }
            exit_code = ExitCode.READINESS
        print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        return int(exit_code)

    if arguments.command == "start":
        portable_root = Path(__file__).resolve().parents[2] / "config" / "herdr-flow"
        if not (portable_root / "providers.yaml").is_file():
            payload = {
                "schema": "herdr-flow.foreground-event@1",
                "event": "not_ready",
                "reason_code": "portable_configuration_missing",
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(
                    "herdr-flow portable configuration is not installed",
                    file=sys.stderr,
                )
            return int(ExitCode.READINESS)
        payload = {
            "schema": "herdr-flow.foreground-event@1",
            "event": "not_ready",
            "reason_code": "runtime_context_required",
        }
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            print("herdr-flow runtime context is not ready", file=sys.stderr)
        return int(ExitCode.READINESS)

    if arguments.command == "status":
        try:
            payload = status_payload(
                RunStore.default(),
                arguments.run_id,
                live_requested=arguments.live,
            )
        except RunNotFoundError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_not_found",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run not found: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.RUN_NOT_FOUND)
        except RunBusyError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_busy",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run is already owned: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.BUSY)
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            print(
                f"run={payload['run_id']} phase={payload['phase']} "
                f"state_seq={payload['state_seq']} mode={payload['mode']}"
            )
        return int(ExitCode.SUCCESS)

    if arguments.command == "inspect":
        if arguments.attempt is not None and arguments.stage is None:
            parser.error("inspect --attempt requires --stage")
        try:
            payload = inspect_payload(
                RunStore.default(),
                arguments.run_id,
                include_journal=arguments.journal,
                stage=arguments.stage,
                attempt=arguments.attempt,
                include_operations=arguments.operations,
                artifact=arguments.artifact,
            )
        except RunNotFoundError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_not_found",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run not found: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.RUN_NOT_FOUND)
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            print(
                f"run={payload['run_id']} mode={payload['mode']} "
                f"problems={len(payload['problems'])}"
            )
        return int(ExitCode.SUCCESS)

    if arguments.command == "diagnose":
        try:
            payload = diagnose_payload(RunStore.default(), arguments.run_id)
        except RunNotFoundError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_not_found",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run not found: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.RUN_NOT_FOUND)
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            print(
                f"run={payload['run_id']} phase={payload['phase']} "
                f"findings={len(payload['findings'])}"
            )
        return int(ExitCode.SUCCESS)

    if arguments.command == "cancel":
        store = RunStore.default()
        try:
            payload = submit_cancel(
                store,
                arguments.run_id,
                request_id=f"control_{secrets.token_hex(16)}",
                reason=arguments.reason,
                caller={"pid": os.getpid(), "command": "cancel"},
                created_at=datetime.now(timezone.utc)
                .isoformat()
                .replace("+00:00", "Z"),
            )
        except RunNotFoundError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_not_found",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run not found: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.RUN_NOT_FOUND)
        except RunStoreError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "inspection_only",
                "reason_code": "durable_state_invalid",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(
                    f"Run is inspection-only: {arguments.run_id}",
                    file=sys.stderr,
                )
            return int(ExitCode.INSPECTION_ONLY)
        driven = None
        waited_exit: ExitCode | None = None
        try:
            driven = ForegroundCoordinator(store).resume(arguments.run_id)
        except RunBusyError:
            pass
        if driven is not None:
            final_event = driven.events[-1]
            payload = {
                "schema": "herdr-flow.cancel@1",
                "status": (
                    "cancelled"
                    if driven.exit_code is ExitCode.CANCELLED
                    else "human_required"
                ),
                "run_id": arguments.run_id,
                "request_id": payload["request_id"],
                "request_reference": payload["request_reference"],
                "request_digest": payload["request_digest"],
                "final_event": final_event["event"],
                "reason_code": final_event.get("reason_code"),
            }
        elif arguments.wait:
            request_id = str(payload["request_id"])
            while True:
                inspection = store.inspect(arguments.run_id)
                snapshot = inspection.snapshot
                if snapshot is None:
                    payload = {
                        "schema": "herdr-flow.cancel@1",
                        "status": "inspection_only",
                        "run_id": arguments.run_id,
                        "request_id": request_id,
                        "reason_code": "durable_state_invalid",
                    }
                    waited_exit = ExitCode.INSPECTION_ONLY
                    break
                disposition = snapshot.controls.get(request_id)
                disposition_status = (
                    disposition.get("disposition")
                    if isinstance(disposition, Mapping)
                    else None
                )
                if disposition_status is not None and disposition_status != "accepted":
                    payload = {
                        "schema": "herdr-flow.cancel@1",
                        "status": "rejected",
                        "run_id": arguments.run_id,
                        "request_id": request_id,
                        "reason_code": disposition.get("reason"),
                    }
                    waited_exit = ExitCode.CONTROL_REJECTED
                    break
                disposition_seq = next(
                    (
                        record.get("state_seq")
                        for record in inspection.journal
                        if record.get("event_type") == "control_disposition"
                        and isinstance(record.get("data"), Mapping)
                        and record["data"].get("request_id") == request_id
                        and record["data"].get("disposition") == "accepted"
                    ),
                    None,
                )
                cancel_seq = next(
                    (
                        record.get("state_seq")
                        for record in inspection.journal
                        if record.get("event_type") == "cancel_requested"
                        and type(record.get("state_seq")) is int
                        and type(disposition_seq) is int
                        and record["state_seq"] > disposition_seq
                    ),
                    None,
                )
                post_cancel_blocker = (
                    next(
                        (
                            record
                            for record in reversed(inspection.journal)
                            if record.get("event_type") == "human_required"
                            and type(record.get("state_seq")) is int
                            and type(cancel_seq) is int
                            and record["state_seq"] > cancel_seq
                        ),
                        None,
                    )
                    if snapshot.phase == "human_required"
                    else None
                )
                cancellation_blocked = post_cancel_blocker is not None
                blocker_data = (
                    post_cancel_blocker.get("data")
                    if isinstance(post_cancel_blocker, Mapping)
                    else None
                )
                blocker_reason = (
                    blocker_data.get("reason_code")
                    if isinstance(blocker_data, Mapping)
                    else None
                )
                if disposition_status == "accepted" and (
                    snapshot.phase == "cancelled" or cancellation_blocked
                ):
                    waited_exit = (
                        ExitCode.CANCELLED
                        if snapshot.phase == "cancelled"
                        else ExitCode.HUMAN_REQUIRED
                    )
                    payload = {
                        "schema": "herdr-flow.cancel@1",
                        "status": snapshot.phase,
                        "run_id": arguments.run_id,
                        "request_id": request_id,
                        "final_event": (
                            "run_cancelled"
                            if snapshot.phase == "cancelled"
                            else "human_required"
                        ),
                        "reason_code": (
                            blocker_reason if cancellation_blocked else None
                        ),
                    }
                    break
                time.sleep(0.05)
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            print(
                f"cancel request accepted: {payload['request_id']} "
                f"run={payload['run_id']}"
            )
        return int(
            driven.exit_code
            if driven is not None
            else waited_exit or ExitCode.SUCCESS
        )

    if arguments.command == "resolve":
        input_value = None
        if arguments.input is not None:
            try:
                input_value = json.loads(
                    arguments.input.read_text(encoding="utf-8")
                )
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                parser.error(f"invalid resolution input: {error}")
        store = RunStore.default()
        try:
            payload = submit_resolution(
                store,
                arguments.run_id,
                request_id=f"control_{secrets.token_hex(16)}",
                blocking_state_seq=arguments.event,
                state_digest=arguments.state_digest,
                resolution_type=arguments.resolution_type,
                input_value=input_value,
                caller={"pid": os.getpid(), "command": "resolve"},
                created_at=datetime.now(timezone.utc)
                .isoformat()
                .replace("+00:00", "Z"),
            )
        except RunNotFoundError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_not_found",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run not found: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.RUN_NOT_FOUND)
        except RunStoreError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "inspection_only",
                "reason_code": "durable_state_invalid",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(
                    f"Run is inspection-only: {arguments.run_id}",
                    file=sys.stderr,
                )
            return int(ExitCode.INSPECTION_ONLY)
        consumed = None
        resolution_exit = ExitCode.SUCCESS
        abort_requested = False
        try:
            with store.mutate(arguments.run_id) as owner:
                consumed = consume_control(owner, payload["request_id"])
                if (
                    consumed.disposition == "accepted"
                    and consumed.resolution_type == "abort"
                ):
                    abort_requested = True
        except RunBusyError:
            pass
        if consumed is not None:
            payload = {
                "schema": "herdr-flow.resolve@1",
                "status": consumed.disposition,
                "run_id": arguments.run_id,
                "request_id": consumed.request_id,
                "resolution_type": consumed.resolution_type,
                "reason_code": consumed.reason,
                "requires_explicit_resume": (
                    consumed.disposition == "accepted"
                    and consumed.resolution_type != "abort"
                ),
            }
        if abort_requested:
            cancellation = ForegroundCoordinator(store).resume(arguments.run_id)
            resolution_exit = cancellation.exit_code
            final_event = cancellation.events[-1]
            payload["status"] = (
                "cancelled"
                if resolution_exit is ExitCode.CANCELLED
                else "human_required"
            )
            payload["final_event"] = final_event["event"]
            payload["reason_code"] = final_event.get("reason_code")
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            disposition_text = (
                "accepted"
                if payload.get("status") in {"accepted", "cancelled"}
                else "rejected"
            )
            print(
                f"resolution {disposition_text}: {payload['request_id']} "
                f"type={payload['resolution_type']} run={payload['run_id']}"
            )
        if consumed is not None and consumed.disposition != "accepted":
            return int(ExitCode.CONTROL_REJECTED)
        return int(resolution_exit)

    if arguments.command == "resume":
        stop_controller = StopController()
        store = RunStore.default()
        coordinator = ForegroundCoordinator(
            store,
            stop_controller=stop_controller,
        )
        if not arguments.json:
            try:
                resume_inspection = store.inspect(arguments.run_id)
            except RunNotFoundError:
                resume_inspection = None
            if (
                resume_inspection is not None
                and resume_inspection.snapshot is not None
                and resume_inspection.snapshot.phase
                not in {"succeeded", "failed", "cancelled"}
            ):
                print(
                    "Ctrl-C stops the Coordinator; it does not cancel the Run.\n"
                    f"Use `herdr-flow cancel {arguments.run_id}` to interrupt "
                    "roles and run teardown.",
                    file=sys.stderr,
                )
        try:
            with ForegroundSignals(stop_controller):
                result = coordinator.resume(arguments.run_id)
        except ImmediateCoordinatorExit:
            return int(ExitCode.RESUME_REQUIRED)
        except RunNotFoundError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_not_found",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run not found: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.RUN_NOT_FOUND)
        except RunBusyError:
            payload = {
                "schema": "herdr-flow.error@1",
                "status": "error",
                "reason_code": "run_busy",
                "run_id": arguments.run_id,
            }
            if arguments.json:
                print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
            else:
                print(f"Run is already owned: {arguments.run_id}", file=sys.stderr)
            return int(ExitCode.BUSY)
        for event in result.events:
            if arguments.json:
                print(json.dumps(event, sort_keys=True, separators=(",", ":")))
            else:
                print(
                    f"run={event['run_id']} event={event['event']} "
                    f"phase={event.get('phase', 'unknown')}"
                )
        return int(result.exit_code)

    if arguments.command == "agent" and arguments.agent_command == "launch":
        try:
            plan = ProviderLauncher.prepare(
                role=arguments.role,
                inherited_environment=os.environ,
                now=datetime.now(timezone.utc),
            )
        except ProviderLaunchError as exc:
            print(
                json.dumps(
                    {"reason_code": exc.reason_code, "status": "not_ready"},
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                file=sys.stderr,
            )
            return int(ExitCode.READINESS)
        try:
            ProviderLauncher.verify_before_exec(plan)
            os.execve(plan.executable, plan.argv, dict(plan.environment))
        except (OSError, ValueError, ProviderLaunchError) as exc:
            print(
                json.dumps(
                    {
                        "reason_code": getattr(
                            exc, "reason_code", "provider_unavailable"
                        ),
                        "status": "not_ready",
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                file=sys.stderr,
            )
            return int(ExitCode.READINESS)
        raise AssertionError("os.execve returned unexpectedly")

    if arguments.command == "doctor" and arguments.doctor_command == "providers":
        filters = (arguments.provider, arguments.profile)
        safe_filters = all(
            value is None
            or (value and "\x00" not in value and "\n" not in value and "\r" not in value)
            for value in filters
        )
        public_readiness_filters = all(
            _public_profile_filter(value) for value in filters
        )
        if not safe_filters or (
            arguments.readiness and not public_readiness_filters
        ):
            payload = {
                "schema": "herdr-flow.doctor.providers@1",
                "status": "not_ready",
                "reason_code": "provider_filter_invalid",
            }
            exit_code = ExitCode.READINESS
        elif arguments.readiness:
            if (
                arguments.launch_context is not None
                or arguments.launch_context_digest is not None
            ):
                parser.error(
                    "doctor providers --readiness cannot use launch-context flags"
                )
            try:
                from .provider_qualification_catalog import (
                    probe_configured_trae_readiness,
                    readiness_doctor_payload,
                )
                release_root = _qualification_release_root()
                portable_root = (
                    arguments.portable_root
                    or release_root / "config" / "herdr-flow"
                )
                local_root = arguments.local_root or _user_root(
                    "XDG_CONFIG_HOME", ".config"
                ) / "herdr-flow"
                certification_root = (
                    arguments.certification_root
                    or _user_root("XDG_STATE_HOME", ".local/state")
                    / "herdr-flow"
                    / "certifications"
                )
                hc_value = arguments.hc or shutil.which("hc")
                if hc_value is None:
                    raise FileNotFoundError("Herdr Core executable is unavailable")
                result = probe_configured_trae_readiness(
                    portable_root=portable_root,
                    local_root=local_root,
                    certification_root=certification_root,
                    hc_executable=Path(hc_value),
                    trae_home=(
                        arguments.trae_home
                        or Path(os.environ.get("TRAE_HOME", Path.home() / ".trae"))
                    ),
                    provider_filter=arguments.provider,
                    permission_profile_filter=arguments.profile,
                )
                payload = readiness_doctor_payload(result)
                exit_code = (
                    ExitCode.SUCCESS
                    if payload["status"] == "ready"
                    else ExitCode.READINESS
                )
            except Exception as exc:
                payload = {
                    "schema": READINESS_PROBE_VERSION,
                    "status": "not_ready",
                    "reason_code": _public_reason_code(
                        exc, "readiness_probe_unavailable"
                    ),
                    "diagnosis": "readiness_probe_incomplete",
                    "cases": [],
                }
                exit_code = ExitCode.READINESS
        elif arguments.qualify:
            if (
                arguments.launch_context is not None
                or arguments.launch_context_digest is not None
            ):
                parser.error("doctor providers --qualify cannot use launch-context flags")
            try:
                release_root = _qualification_release_root()
                portable_root = (
                    arguments.portable_root
                    or release_root / "config" / "herdr-flow"
                )
                local_root = arguments.local_root or _user_root(
                    "XDG_CONFIG_HOME", ".config"
                ) / "herdr-flow"
                template_root = (
                    arguments.template_root
                    or release_root / "config" / "herdr-core" / "templates"
                )
                certification_root = (
                    arguments.certification_root
                    or _user_root("XDG_STATE_HOME", ".local/state")
                    / "herdr-flow"
                    / "certifications"
                )
                hc_value = arguments.hc or shutil.which("hc")
                if hc_value is None:
                    raise FileNotFoundError("Herdr Core executable is unavailable")
                results = qualify_configured_trae_profiles(
                    portable_root=portable_root,
                    local_root=local_root,
                    template_root=template_root,
                    certification_root=certification_root,
                    hc_executable=Path(hc_value),
                    trae_home=(
                        arguments.trae_home
                        or Path(os.environ.get("TRAE_HOME", Path.home() / ".trae"))
                    ),
                    provider_filter=arguments.provider,
                    permission_profile_filter=arguments.profile,
                )
                payload = qualification_doctor_payload(results)
                exit_code = (
                    ExitCode.SUCCESS
                    if payload["status"] == "ready"
                    else ExitCode.READINESS
                )
            except Exception as exc:
                payload = {
                    "schema": "herdr-flow.provider-qualification-catalog@1",
                    "status": "not_ready",
                    "reason_code": getattr(
                        exc, "reason_code", "provider_qualification_unavailable"
                    ),
                    "profiles": [],
                    "counts": {"total": 0, "passed": 0, "failed": 0},
                }
                exit_code = ExitCode.READINESS
        elif arguments.launch_context is None or arguments.launch_context_digest is None:
            payload = {
                "schema": "herdr-flow.doctor.providers@1",
                "status": "not_ready",
                "reason_code": "provider_context_required",
            }
            exit_code = ExitCode.READINESS
        else:
            try:
                payload = ProviderLauncher.doctor(
                    context_path=arguments.launch_context,
                    context_digest=Sha256Digest.parse(
                        arguments.launch_context_digest
                    ),
                    provider=arguments.provider,
                    permission_profile=arguments.profile,
                    now=datetime.now(timezone.utc),
                )
                exit_code = (
                    ExitCode.SUCCESS
                    if payload["status"] == "ready"
                    else ExitCode.READINESS
                )
            except (ProviderLaunchError, ValueError) as exc:
                payload = {
                    "schema": "herdr-flow.doctor.providers@1",
                    "status": "not_ready",
                    "reason_code": getattr(
                        exc, "reason_code", "launch_context_invalid"
                    ),
                }
                exit_code = ExitCode.READINESS
        if (
            safe_filters
            and (not arguments.readiness or public_readiness_filters)
            and arguments.provider is not None
        ):
            payload.setdefault("provider", arguments.provider)
        if (
            safe_filters
            and (not arguments.readiness or public_readiness_filters)
            and arguments.profile is not None
        ):
            payload.setdefault("permission_profile", arguments.profile)
        if arguments.json:
            print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        else:
            fields = (
                f"status={payload['status']}",
                f"reason_code={payload['reason_code'] or 'none'}",
                *(
                    (f"provider={payload['provider']}",)
                    if "provider" in payload
                    else ()
                ),
                *(
                    (f"profile={payload['permission_profile']}",)
                    if "permission_profile" in payload
                    else ()
                ),
            )
            print(" ".join(fields))
        return int(exit_code)

    parser.error("a supported command is required")


def _qualification_release_root() -> Path:
    candidates = (
        Path(sys.argv[0]).resolve(),
        Path(__file__).resolve(),
    )
    for candidate in candidates:
        for parent in candidate.parents:
            if (parent / "config" / "herdr-flow" / "providers.yaml").is_file():
                return parent
    raise FileNotFoundError("portable Provider configuration is unavailable")


def _user_root(environment_name: str, fallback: str) -> Path:
    value = os.environ.get(environment_name)
    return Path(value) if value else Path.home() / fallback


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI with a stable boundary for every non-usage failure."""

    json_requested = False
    try:
        arguments = tuple(argv) if argv is not None else tuple(sys.argv[1:])
        json_requested = "--json" in arguments
        return _main(arguments)
    except RunNotFoundError:
        reason_code = "run_not_found"
        exit_code = ExitCode.RUN_NOT_FOUND
    except RunBusyError:
        reason_code = "run_busy"
        exit_code = ExitCode.BUSY
    except RunStoreError:
        reason_code = "durable_state_invalid"
        exit_code = ExitCode.INSPECTION_ONLY
    except DeploymentError as error:
        reason_code = error.reason_code
        exit_code = error.exit_code
    except Exception:
        reason_code = "unexpected_internal_error"
        exit_code = ExitCode.INTERNAL

    if json_requested:
        print(
            json.dumps(
                {
                    "schema": "herdr-flow.error@1",
                    "status": "error",
                    "reason_code": reason_code,
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
            file=sys.stderr,
        )
    else:
        print(f"herdr-flow failed: {reason_code}", file=sys.stderr)
    return int(exit_code)
