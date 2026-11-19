from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
from types import MappingProxyType
from typing import Mapping
import unittest

from .bug_loop import BUG_ESCALATION_REASON_CODES
from .canonical import JsonValue, canonical_json_bytes
from .digests import canonical_sha256


ACCEPTANCE_CATALOG_SCHEMA = "herdr-flow.acceptance-catalog@1"
ACCEPTANCE_TIERS = frozenset({"T0", "T1", "T2", "T3"})
_CASE_KEYS = frozenset(
    {
        "id",
        "tier",
        "contract",
        "invariant",
        "seam",
        "test",
        "fixture",
        "scripted_inputs",
        "clock",
        "id_source",
        "property_seed",
        "expected",
        "required_evidence",
        "teardown_assertions",
    }
)
_EXPECTED_KEYS = frozenset(
    {
        "state",
        "gate",
        "journal_events",
        "operation_count",
        "side_effect",
        "reason_code",
        "cli_output",
        "exit_class",
    }
)


class AcceptanceError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class AcceptanceCase:
    case_id: str
    tier: str
    test: str


@dataclass(frozen=True, slots=True)
class AcceptanceCatalog:
    schema: str
    cases: tuple[AcceptanceCase, ...]
    stable_reason_codes: Mapping[str, tuple[str, ...]]
    catalog_digest: str

    @classmethod
    def load(cls, path: Path) -> "AcceptanceCatalog":
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise AcceptanceError(
                "acceptance_catalog_invalid", "acceptance catalog is not valid JSON"
            ) from error
        if not isinstance(value, dict) or value.get("schema") != ACCEPTANCE_CATALOG_SCHEMA:
            raise AcceptanceError(
                "acceptance_catalog_invalid", "acceptance catalog schema is unsupported"
            )
        raw_cases = value.get("cases")
        if not isinstance(raw_cases, list) or not raw_cases:
            raise AcceptanceError(
                "acceptance_catalog_invalid", "acceptance catalog cases are required"
            )
        cases: list[AcceptanceCase] = []
        seen_ids: set[str] = set()
        selectors: set[str] = set()
        for raw_case in raw_cases:
            if not isinstance(raw_case, dict) or set(raw_case) != set(_CASE_KEYS):
                raise AcceptanceError(
                    "acceptance_catalog_invalid",
                    "acceptance case fields do not match the versioned contract",
                )
            case_id = raw_case.get("id")
            tier = raw_case.get("tier")
            selector = raw_case.get("test")
            if (
                not isinstance(case_id, str)
                or not case_id
                or case_id in seen_ids
                or tier not in ACCEPTANCE_TIERS
                or not isinstance(selector, str)
                or not selector
            ):
                raise AcceptanceError(
                    "acceptance_catalog_invalid",
                    "acceptance case identity, tier, or selector is invalid",
                )
            for field in ("contract", "invariant", "seam", "fixture", "clock", "id_source"):
                if not isinstance(raw_case.get(field), str) or not raw_case[field]:
                    raise AcceptanceError(
                        "acceptance_catalog_invalid",
                        f"acceptance case {case_id} has invalid {field}",
                    )
            for field in ("scripted_inputs", "required_evidence", "teardown_assertions"):
                items = raw_case.get(field)
                if (
                    not isinstance(items, list)
                    or not items
                    or any(not isinstance(item, str) or not item for item in items)
                ):
                    raise AcceptanceError(
                        "acceptance_catalog_invalid",
                        f"acceptance case {case_id} has invalid {field}",
                    )
            property_seed = raw_case.get("property_seed")
            if property_seed is not None and type(property_seed) is not int:
                raise AcceptanceError(
                    "acceptance_catalog_invalid",
                    f"acceptance case {case_id} has an invalid property seed",
                )
            expected = raw_case.get("expected")
            if not isinstance(expected, dict) or set(expected) != set(_EXPECTED_KEYS):
                raise AcceptanceError(
                    "acceptance_catalog_invalid",
                    f"acceptance case {case_id} has invalid expected facts",
                )
            if (
                type(expected.get("journal_events")) is not int
                or type(expected.get("operation_count")) is not int
                or any(
                    not isinstance(expected.get(field), str) or not expected[field]
                    for field in ("state", "gate", "side_effect", "cli_output")
                )
                or (
                    expected.get("reason_code") is not None
                    and not isinstance(expected.get("reason_code"), str)
                )
                or not isinstance(expected.get("exit_class"), (str, int))
            ):
                raise AcceptanceError(
                    "acceptance_catalog_invalid",
                    f"acceptance case {case_id} expected facts are malformed",
                )
            seen_ids.add(case_id)
            selectors.add(selector)
            cases.append(AcceptanceCase(case_id=case_id, tier=tier, test=selector))

        raw_reasons = value.get("stable_reason_codes")
        if not isinstance(raw_reasons, dict):
            raise AcceptanceError(
                "acceptance_catalog_invalid",
                "stable Bug escalation reason coverage is required",
            )
        if set(raw_reasons) != set(BUG_ESCALATION_REASON_CODES):
            raise AcceptanceError(
                "acceptance_reason_coverage_incomplete",
                "stable Bug escalation reason coverage drifted",
            )
        reason_coverage: dict[str, tuple[str, ...]] = {}
        for reason_code, raw_selectors in sorted(raw_reasons.items()):
            if (
                not isinstance(raw_selectors, list)
                or not raw_selectors
                or any(
                    not isinstance(selector, str) or selector not in selectors
                    for selector in raw_selectors
                )
                or len(set(raw_selectors)) != len(raw_selectors)
            ):
                raise AcceptanceError(
                    "acceptance_reason_coverage_incomplete",
                    f"stable reason coverage is invalid: {reason_code}",
                )
            reason_coverage[reason_code] = tuple(raw_selectors)
        return cls(
            schema=ACCEPTANCE_CATALOG_SCHEMA,
            cases=tuple(cases),
            stable_reason_codes=MappingProxyType(reason_coverage),
            catalog_digest=str(canonical_sha256(value)),
        )

    def load_test_selectors(self) -> Mapping[str, int]:
        loaded: dict[str, int] = {}
        for selector in sorted({case.test for case in self.cases}):
            loader = unittest.TestLoader()
            suite = loader.loadTestsFromName(selector)
            if loader.errors:
                raise AcceptanceError(
                    "acceptance_selector_invalid",
                    f"acceptance selector cannot be loaded: {selector}",
                )
            count = suite.countTestCases()
            if count < 1:
                raise AcceptanceError(
                    "acceptance_selector_invalid",
                    f"acceptance selector is empty: {selector}",
                )
            loaded[selector] = count
        return MappingProxyType(loaded)


@dataclass(frozen=True, slots=True)
class AcceptanceTierResult:
    schema: str
    tier: str
    case_ids: tuple[str, ...]
    selectors: tuple[str, ...]
    passed: tuple[str, ...]
    failures: tuple[str, ...]
    errors: tuple[str, ...]
    skipped: tuple[str, ...]
    expected_failures: tuple[str, ...]
    unexpected_successes: tuple[str, ...]
    attempts: int
    accepted: bool


class AcceptanceRunner:
    def __init__(
        self,
        *,
        catalog: AcceptanceCatalog,
        repo_root: Path,
        python: Path | None = None,
        offline_dependency_cache: Path | None = None,
        tier_timeout_seconds: int = 3600,
    ) -> None:
        self.catalog = catalog
        self.repo_root = repo_root.resolve()
        self.python = Path(os.path.abspath(python or Path(sys.executable)))
        self.offline_dependency_cache = (
            offline_dependency_cache.resolve()
            if offline_dependency_cache is not None
            else None
        )
        if type(tier_timeout_seconds) is not int or tier_timeout_seconds < 1:
            raise AcceptanceError(
                "acceptance_runtime_invalid", "acceptance tier timeout is invalid"
            )
        self.tier_timeout_seconds = tier_timeout_seconds
        if not self.python.is_file() or not (self.repo_root / "src").is_dir():
            raise AcceptanceError(
                "acceptance_runtime_invalid", "acceptance runtime paths are invalid"
            )

    def run_tier(self, tier: str) -> AcceptanceTierResult:
        if tier not in ACCEPTANCE_TIERS:
            raise AcceptanceError(
                "acceptance_tier_invalid", f"unsupported acceptance tier: {tier}"
            )
        cases = tuple(case for case in self.catalog.cases if case.tier == tier)
        selectors = tuple(sorted({case.test for case in cases}))
        if not cases or not selectors:
            raise AcceptanceError(
                "acceptance_tier_incomplete", f"acceptance tier has no cases: {tier}"
            )
        with tempfile.TemporaryDirectory(prefix="herdr-flow-acceptance-") as temporary:
            root = Path(temporary)
            selector_path = root / "selectors.json"
            selector_path.write_text(
                json.dumps(selectors, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            environment = self._environment(root, tier=tier)
            try:
                completed = subprocess.run(
                    [
                        str(self.python),
                        "-m",
                        "herdr_flow.acceptance_worker",
                        "--tier",
                        tier,
                        "--selectors",
                        str(selector_path),
                    ],
                    cwd=self.repo_root,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                    timeout=self.tier_timeout_seconds,
                )
            except subprocess.TimeoutExpired as error:
                raise AcceptanceError(
                    "acceptance_timeout", f"acceptance tier timed out: {tier}"
                ) from error
            try:
                payload = json.loads(completed.stdout)
            except (UnicodeError, json.JSONDecodeError) as error:
                raise AcceptanceError(
                    "acceptance_result_invalid",
                    f"acceptance worker returned invalid output for {tier}",
                ) from error
            result = self._result_from_payload(
                payload,
                tier=tier,
                case_ids=tuple(case.case_id for case in cases),
                selectors=selectors,
                returncode=completed.returncode,
            )
        return result

    def _environment(self, root: Path, *, tier: str) -> dict[str, str]:
        environment = {
            key: os.environ[key]
            for key in (
                "LANG",
                "LC_ALL",
                "LOGNAME",
                "PATH",
                "SHELL",
                "TMPDIR",
                "USER",
                "__CF_USER_TEXT_ENCODING",
            )
            if key in os.environ
        }
        environment.update(
            {
                "HOME": str(root / "home"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": str(self.repo_root / "src"),
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "data"),
                "XDG_STATE_HOME": str(root / "state"),
                "UV_OFFLINE": "1",
                "UV_PYTHON_DOWNLOADS": "never",
            }
        )
        if self.offline_dependency_cache is not None:
            if not self.offline_dependency_cache.is_dir():
                raise AcceptanceError(
                    "acceptance_runtime_invalid",
                    "offline dependency cache does not exist",
                )
            environment["UV_CACHE_DIR"] = str(self.offline_dependency_cache)
        if tier == "T3":
            environment["HERDR_FLOW_T3_LIVE"] = "1"
        return environment

    @staticmethod
    def _result_from_payload(
        payload: object,
        *,
        tier: str,
        case_ids: tuple[str, ...],
        selectors: tuple[str, ...],
        returncode: int,
    ) -> AcceptanceTierResult:
        if not isinstance(payload, dict) or payload.get("schema") != "herdr-flow.acceptance-worker-result@1":
            raise AcceptanceError(
                "acceptance_result_invalid", "acceptance worker result schema is invalid"
            )
        if payload.get("tier") != tier or payload.get("attempts") != 1:
            raise AcceptanceError(
                "acceptance_result_invalid", "acceptance worker result identity drifted"
            )

        def identifiers(field: str) -> tuple[str, ...]:
            value = payload.get(field)
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item for item in value
            ):
                raise AcceptanceError(
                    "acceptance_result_invalid",
                    f"acceptance worker result has invalid {field}",
                )
            return tuple(value)

        passed = identifiers("passed")
        failures = identifiers("failures")
        errors = identifiers("errors")
        skipped = identifiers("skipped")
        expected_failures = identifiers("expected_failures")
        unexpected_successes = identifiers("unexpected_successes")
        accepted = (
            returncode == 0
            and set(passed) == set(selectors)
            and len(passed) == len(selectors)
            and not failures
            and not errors
            and not skipped
            and not expected_failures
            and not unexpected_successes
        )
        return AcceptanceTierResult(
            schema="herdr-flow.acceptance-tier-result@1",
            tier=tier,
            case_ids=case_ids,
            selectors=selectors,
            passed=passed,
            failures=failures,
            errors=errors,
            skipped=skipped,
            expected_failures=expected_failures,
            unexpected_successes=unexpected_successes,
            attempts=1,
            accepted=accepted,
        )


@dataclass(frozen=True, slots=True)
class AcceptanceInputSet:
    schema: str
    groups: Mapping[str, str]
    input_digest: str
    record: Mapping[str, JsonValue]

    @classmethod
    def capture(
        cls,
        root: Path,
        *,
        groups: Mapping[str, tuple[str, ...]],
    ) -> "AcceptanceInputSet":
        canonical_root = root.resolve()
        if not canonical_root.is_dir() or not isinstance(groups, Mapping) or not groups:
            raise AcceptanceError(
                "acceptance_input_invalid", "acceptance input root or groups are invalid"
            )
        group_records: dict[str, JsonValue] = {}
        group_digests: dict[str, str] = {}
        seen_paths: set[str] = set()
        for group, relative_paths in sorted(groups.items()):
            if (
                not isinstance(group, str)
                or not group
                or not isinstance(relative_paths, tuple)
                or not relative_paths
            ):
                raise AcceptanceError(
                    "acceptance_input_invalid", "acceptance input group is invalid"
                )
            files: list[dict[str, JsonValue]] = []
            for relative in sorted(relative_paths):
                if not isinstance(relative, str):
                    raise AcceptanceError(
                        "acceptance_input_invalid", "acceptance input path is invalid"
                    )
                pure = PurePosixPath(relative)
                if (
                    pure.is_absolute()
                    or not pure.parts
                    or any(part in {"", ".", ".."} for part in pure.parts)
                    or relative in seen_paths
                ):
                    raise AcceptanceError(
                        "acceptance_input_invalid",
                        f"acceptance input path is unsafe or duplicated: {relative}",
                    )
                path = canonical_root.joinpath(*pure.parts)
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(canonical_root):
                    raise AcceptanceError(
                        "acceptance_input_invalid",
                        f"acceptance input is not a confined regular file: {relative}",
                    )
                data = path.read_bytes()
                seen_paths.add(relative)
                files.append(
                    {
                        "path": relative,
                        "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                )
            group_record: dict[str, JsonValue] = {"files": files}
            group_records[group] = group_record
            group_digests[group] = str(canonical_sha256(group_record))
        content: dict[str, JsonValue] = {
            "schema": "herdr-flow.acceptance-input-set@1",
            "groups": group_records,
            "group_digests": group_digests,
        }
        input_digest = str(canonical_sha256(content))
        record = {**content, "input_digest": input_digest}
        return cls(
            schema="herdr-flow.acceptance-input-set@1",
            groups=MappingProxyType(group_digests),
            input_digest=input_digest,
            record=MappingProxyType(record),
        )


@dataclass(frozen=True, slots=True)
class AcceptanceManifest:
    schema: str
    manifest_digest: str
    accepted: bool
    record: Mapping[str, JsonValue]

    @classmethod
    def create(
        cls,
        *,
        source_revision: str,
        inputs: AcceptanceInputSet,
        catalog: AcceptanceCatalog,
        tier_results: tuple[AcceptanceTierResult, ...],
        host: Mapping[str, str],
        core_contract: Mapping[str, JsonValue],
    ) -> "AcceptanceManifest":
        if (
            not isinstance(source_revision, str)
            or len(source_revision) != 40
            or any(character not in "0123456789abcdef" for character in source_revision)
            or not isinstance(inputs, AcceptanceInputSet)
            or not isinstance(catalog, AcceptanceCatalog)
        ):
            raise AcceptanceError(
                "acceptance_manifest_invalid", "source or input identity is invalid"
            )
        by_tier = {result.tier: result for result in tier_results}
        if len(tier_results) != 4 or set(by_tier) != set(ACCEPTANCE_TIERS):
            raise AcceptanceError(
                "acceptance_manifest_invalid", "exactly one T0 through T3 result is required"
            )
        if set(host) != {"os", "architecture"} or any(
            not isinstance(value, str) or not value for value in host.values()
        ):
            raise AcceptanceError(
                "acceptance_manifest_invalid", "acceptance host identity is invalid"
            )
        if set(core_contract) != {
            "version",
            "protocol_generation",
            "schema_sha256",
        }:
            raise AcceptanceError(
                "acceptance_manifest_invalid", "Core contract identity is incomplete"
            )
        version = core_contract.get("version")
        generation = core_contract.get("protocol_generation")
        schema_sha256 = core_contract.get("schema_sha256")
        if (
            not isinstance(version, str)
            or not version
            or type(generation) is not int
            or generation < 1
            or not isinstance(schema_sha256, str)
            or len(schema_sha256) != 64
            or any(character not in "0123456789abcdef" for character in schema_sha256)
        ):
            raise AcceptanceError(
                "acceptance_manifest_invalid", "Core contract identity is invalid"
            )

        failure_reasons: list[str] = []
        tier_records: list[dict[str, JsonValue]] = []
        for tier in ("T0", "T1", "T2", "T3"):
            result = by_tier[tier]
            required_cases = tuple(
                case.case_id for case in catalog.cases if case.tier == tier
            )
            required_selectors = tuple(
                sorted({case.test for case in catalog.cases if case.tier == tier})
            )
            if result.schema != "herdr-flow.acceptance-tier-result@1" or result.attempts != 1:
                raise AcceptanceError(
                    "acceptance_manifest_invalid", f"acceptance result is invalid: {tier}"
                )
            if result.case_ids != required_cases or result.selectors != required_selectors:
                raise AcceptanceError(
                    "acceptance_case_coverage_incomplete",
                    f"acceptance result does not cover the exact catalog: {tier}",
                )
            computed_acceptance = (
                set(result.passed) == set(required_selectors)
                and len(result.passed) == len(required_selectors)
                and not result.failures
                and not result.errors
                and not result.skipped
                and not result.expected_failures
                and not result.unexpected_successes
            )
            if result.accepted != computed_acceptance:
                raise AcceptanceError(
                    "acceptance_result_invalid",
                    f"acceptance result predicate is inconsistent: {tier}",
                )
            if not result.accepted:
                failure_reasons.append(f"{tier.lower()}_not_accepted")
            if result.skipped:
                failure_reasons.append(f"{tier.lower()}_skipped")
            if result.expected_failures:
                failure_reasons.append(f"{tier.lower()}_expected_failure")
            if result.unexpected_successes:
                failure_reasons.append(f"{tier.lower()}_unexpected_success")
            tier_records.append(
                {
                    "schema": result.schema,
                    "tier": tier,
                    "case_ids": list(result.case_ids),
                    "selectors": list(result.selectors),
                    "passed": list(result.passed),
                    "failures": list(result.failures),
                    "errors": list(result.errors),
                    "skipped": list(result.skipped),
                    "expected_failures": list(result.expected_failures),
                    "unexpected_successes": list(result.unexpected_successes),
                    "attempts": result.attempts,
                    "accepted": result.accepted,
                }
            )
        if dict(host) != {"os": "darwin", "architecture": "arm64"}:
            failure_reasons.append("host_unsupported")
        accepted = not failure_reasons
        content: dict[str, JsonValue] = {
            "schema": "herdr-flow.acceptance-manifest@1",
            "decision": "merge",
            "source_revision": source_revision,
            "inputs": dict(inputs.record),
            "catalog": {
                "schema": catalog.schema,
                "digest": catalog.catalog_digest,
                "case_count": len(catalog.cases),
            },
            "host": dict(host),
            "core_contract": dict(core_contract),
            "tiers": tier_records,
            "outcome": "accepted" if accepted else "rejected",
            "failure_reasons": failure_reasons,
        }
        manifest_digest = str(canonical_sha256(content))
        record = {**content, "manifest_digest": manifest_digest}
        return cls(
            schema="herdr-flow.acceptance-manifest@1",
            manifest_digest=manifest_digest,
            accepted=accepted,
            record=MappingProxyType(record),
        )

    @classmethod
    def verify(cls, record: Mapping[str, JsonValue]) -> "AcceptanceManifest":
        if not isinstance(record, Mapping) or record.get("schema") != "herdr-flow.acceptance-manifest@1":
            raise AcceptanceError(
                "acceptance_manifest_invalid", "acceptance manifest schema is invalid"
            )
        manifest_digest = record.get("manifest_digest")
        content = dict(record)
        content.pop("manifest_digest", None)
        if not isinstance(manifest_digest, str) or str(canonical_sha256(content)) != manifest_digest:
            raise AcceptanceError(
                "acceptance_manifest_digest_mismatch",
                "acceptance manifest digest does not match its content",
            )
        outcome = record.get("outcome")
        if outcome not in {"accepted", "rejected"}:
            raise AcceptanceError(
                "acceptance_manifest_invalid", "acceptance manifest outcome is invalid"
            )
        tiers = record.get("tiers")
        failure_reasons = record.get("failure_reasons")
        if (
            not isinstance(tiers, list)
            or len(tiers) != 4
            or not isinstance(failure_reasons, list)
            or any(not isinstance(reason, str) or not reason for reason in failure_reasons)
        ):
            raise AcceptanceError(
                "acceptance_manifest_invalid", "acceptance manifest decision is invalid"
            )
        computed_failure_reasons: list[str] = []
        for expected_tier, tier_record in zip(("T0", "T1", "T2", "T3"), tiers):
            if not isinstance(tier_record, dict) or tier_record.get("tier") != expected_tier:
                raise AcceptanceError(
                    "acceptance_manifest_invalid", "acceptance manifest tiers are invalid"
                )

            def identifiers(field: str) -> list[str]:
                value = tier_record.get(field)
                if not isinstance(value, list) or any(
                    not isinstance(item, str) or not item for item in value
                ):
                    raise AcceptanceError(
                        "acceptance_manifest_invalid",
                        f"acceptance manifest {expected_tier} {field} is invalid",
                    )
                return value

            selectors = identifiers("selectors")
            passed = identifiers("passed")
            failures = identifiers("failures")
            errors = identifiers("errors")
            skipped = identifiers("skipped")
            expected_failures = identifiers("expected_failures")
            unexpected_successes = identifiers("unexpected_successes")
            computed_acceptance = (
                tier_record.get("schema") == "herdr-flow.acceptance-tier-result@1"
                and tier_record.get("attempts") == 1
                and set(passed) == set(selectors)
                and len(passed) == len(selectors)
                and not failures
                and not errors
                and not skipped
                and not expected_failures
                and not unexpected_successes
            )
            if tier_record.get("accepted") is not computed_acceptance:
                raise AcceptanceError(
                    "acceptance_manifest_invalid",
                    "acceptance manifest decision is inconsistent",
                )
            if not computed_acceptance:
                computed_failure_reasons.append(f"{expected_tier.lower()}_not_accepted")
            if skipped:
                computed_failure_reasons.append(f"{expected_tier.lower()}_skipped")
            if expected_failures:
                computed_failure_reasons.append(
                    f"{expected_tier.lower()}_expected_failure"
                )
            if unexpected_successes:
                computed_failure_reasons.append(
                    f"{expected_tier.lower()}_unexpected_success"
                )
        if record.get("host") != {"os": "darwin", "architecture": "arm64"}:
            computed_failure_reasons.append("host_unsupported")
        expected_outcome = "accepted" if not computed_failure_reasons else "rejected"
        if failure_reasons != computed_failure_reasons or outcome != expected_outcome:
            raise AcceptanceError(
                "acceptance_manifest_invalid",
                "acceptance manifest decision is inconsistent",
            )
        return cls(
            schema="herdr-flow.acceptance-manifest@1",
            manifest_digest=manifest_digest,
            accepted=outcome == "accepted",
            record=MappingProxyType(dict(record)),
        )

    @classmethod
    def load(cls, path: Path) -> "AcceptanceManifest":
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise AcceptanceError(
                "acceptance_manifest_invalid", "acceptance manifest is not valid JSON"
            ) from error
        if not isinstance(value, dict):
            raise AcceptanceError(
                "acceptance_manifest_invalid", "acceptance manifest must be an object"
            )
        return cls.verify(value)

    def write(self, path: Path) -> None:
        if path.is_symlink():
            raise AcceptanceError(
                "acceptance_manifest_invalid", "manifest output cannot be a symlink"
            )
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = canonical_json_bytes(dict(self.record)) + b"\n"
        if path.exists():
            existing = self.load(path)
            if existing.manifest_digest != self.manifest_digest:
                raise AcceptanceError(
                    "acceptance_manifest_conflict",
                    "manifest output already contains a different decision",
                )
            return
        temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        descriptor: int | None = None
        try:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = None
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except OSError as error:
            raise AcceptanceError(
                "acceptance_manifest_write_failed",
                "acceptance manifest could not be published",
            ) from error
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if temporary.exists():
                temporary.unlink()


def capture_repository_acceptance_inputs(repo_root: Path) -> AcceptanceInputSet:
    root = repo_root.resolve()

    def files_under(relative: str, pattern: str) -> tuple[str, ...]:
        directory = root / relative
        return tuple(
            path.relative_to(root).as_posix()
            for path in sorted(directory.glob(pattern))
            if path.is_file() and not path.is_symlink()
        )

    source = (
        "pyproject.toml",
        *files_under("src/herdr_flow", "*.py"),
        *files_under("config/herdr-flow/workflows", "*.yaml"),
        *files_under("config/herdr-flow/projects", "*.yaml"),
        "config/herdr-flow/providers.yaml",
        *files_under("config/herdr-core/templates", "bug-*.md"),
    )
    groups = {
        "source": tuple(sorted(source)),
        "lock": ("uv.lock",),
        "schemas": files_under("config/herdr-flow/schemas", "*"),
        "tests": files_under("tests", "test_*.py"),
        "fixtures": (
            "tests/acceptance-cases.json",
            *files_under("tests/fixtures", "*"),
        ),
        "contracts": files_under("docs/herdr-flow", "*.md"),
    }
    if any(not paths for paths in groups.values()):
        raise AcceptanceError(
            "acceptance_input_invalid",
            "repository acceptance input group is unexpectedly empty",
        )
    return AcceptanceInputSet.capture(root, groups=groups)
