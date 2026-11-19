from __future__ import annotations

from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import Any, Mapping

from .configuration import WorkflowSource
from .gates import BUG_GATE_CONTRACTS, BUG_GATE_IDS


WORKFLOW_SOURCE_VERSION = "herdr-flow.workflow-source@1"

_IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*\Z")
_SUPPORTED_WORKFLOWS = {"bug-fix": frozenset({"1.0.0"})}
_TERMINAL_TARGETS = frozenset({"$human_required", "$succeeded"})
_STAGE_STATES = frozenset(
    {
        "pending",
        "running",
        "succeeded",
        "failed",
        "human_required",
        "cancelled",
    }
)


class WorkflowError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class TransitionDefinition:
    target: str
    counter: str | None


@dataclass(frozen=True, slots=True)
class CounterDefinition:
    initial: int
    maximum: int


@dataclass(frozen=True, slots=True)
class StageDefinition:
    id: str
    role: str
    template: str
    artifact_schema: str
    gate: str
    needs: tuple[str, ...]
    concurrency_group: str | None
    transitions: Mapping[str, TransitionDefinition]


@dataclass(frozen=True, slots=True)
class ConcurrencyDefinition:
    id: str
    members: tuple[str, ...]
    ready_when: str
    complete_when: str
    gate: str
    transitions: Mapping[str, TransitionDefinition]


@dataclass(frozen=True, slots=True)
class WorkflowDefinition:
    identity: str
    initial_stage: str
    stages: Mapping[str, StageDefinition]
    concurrency: Mapping[str, ConcurrencyDefinition]
    counters: Mapping[str, CounterDefinition]
    escalation_targets: Mapping[str, str]

    @classmethod
    def parse(
        cls,
        source: WorkflowSource,
        *,
        available_schemas: frozenset[str],
    ) -> "WorkflowDefinition":
        if not isinstance(source, WorkflowSource):
            raise WorkflowError(
                "workflow_invalid", "workflow source must be a WorkflowSource"
            )
        if source.schema_version != WORKFLOW_SOURCE_VERSION:
            raise WorkflowError(
                "workflow_unsupported_version",
                "unsupported workflow source schema version",
            )
        supported_versions = _SUPPORTED_WORKFLOWS.get(source.id)
        if supported_versions is None or str(source.version) not in supported_versions:
            raise WorkflowError(
                "workflow_unsupported_version",
                f"unsupported workflow identity: {source.id}@{source.version}",
            )
        if not isinstance(available_schemas, frozenset) or not all(
            isinstance(item, str) and item for item in available_schemas
        ):
            raise WorkflowError(
                "workflow_invalid", "available schemas must be a string frozenset"
            )

        definition = _mapping(source.definition, "workflow definition")
        _exact_fields(
            definition,
            required={
                "initial_stage",
                "stages",
                "concurrency",
                "counters",
                "escalation_targets",
            },
            context="workflow definition",
        )

        counters = _parse_counters(definition["counters"])
        stages = _parse_stages(
            definition["stages"], available_schemas=available_schemas
        )
        concurrency = _parse_concurrency(definition["concurrency"])
        escalation_targets = _parse_escalation_targets(
            definition["escalation_targets"]
        )
        if escalation_targets != {"human_required": "human_required"}:
            raise WorkflowError(
                "workflow_escalation_invalid",
                "Bug Workflow escalation target must map human_required to human_required",
            )
        initial_stage = _identifier(definition["initial_stage"], "initial stage")
        if initial_stage not in stages:
            raise WorkflowError(
                "workflow_reference_invalid",
                f"initial stage does not exist: {initial_stage}",
            )

        _validate_reference_closure(
            stages=stages,
            concurrency=concurrency,
            counters=counters,
            escalation_targets=escalation_targets,
        )
        _validate_reachability(
            initial_stage=initial_stage,
            stages=stages,
            concurrency=concurrency,
        )
        _reject_unbounded_cycles(stages=stages, concurrency=concurrency)

        return cls(
            identity=f"{source.id}@{source.version}",
            initial_stage=initial_stage,
            stages=MappingProxyType(stages),
            concurrency=MappingProxyType(concurrency),
            counters=MappingProxyType(counters),
            escalation_targets=MappingProxyType(escalation_targets),
        )

    def ready_stages(self, stage_states: Mapping[str, str]) -> tuple[str, ...]:
        states = _mapping(stage_states, "stage states")
        unknown = set(states) - set(self.stages)
        if unknown:
            raise WorkflowError(
                "workflow_state_invalid",
                f"stage states contain unknown stages: {', '.join(sorted(unknown))}",
            )
        for stage_id, state in states.items():
            if state not in _STAGE_STATES:
                raise WorkflowError(
                    "workflow_state_invalid",
                    f"stage {stage_id} has unsupported state: {state}",
                )
        ready = {
            stage.id
            for stage in self.stages.values()
            if stage.id not in states
            and all(states.get(required) == "succeeded" for required in stage.needs)
        }
        for group in self.concurrency.values():
            pending_members = tuple(
                member for member in group.members if member not in states
            )
            if pending_members and not all(member in ready for member in pending_members):
                ready.difference_update(pending_members)
        return tuple(stage_id for stage_id in self.stages if stage_id in ready)

    def transition(self, node_id: str, result: str) -> TransitionDefinition:
        node: StageDefinition | ConcurrencyDefinition | None = self.stages.get(node_id)
        if node is None:
            node = self.concurrency.get(node_id)
        if node is None:
            raise WorkflowError(
                "workflow_reference_invalid", f"unknown workflow node: {node_id}"
            )
        try:
            return node.transitions[result]
        except KeyError as exc:
            raise WorkflowError(
                "workflow_transition_invalid",
                f"node {node_id} has no transition for result: {result}",
            ) from exc


def _parse_stages(
    value: Any, *, available_schemas: frozenset[str]
) -> dict[str, StageDefinition]:
    records = _nonempty_list(value, "workflow stages")
    stages: dict[str, StageDefinition] = {}
    for index, raw in enumerate(records):
        record = _mapping(raw, f"workflow stage {index}")
        _exact_fields(
            record,
            required={
                "id",
                "role",
                "template",
                "artifact_schema",
                "gate",
                "needs",
                "concurrency_group",
                "transitions",
            },
            context=f"workflow stage {index}",
        )
        stage_id = _identifier(record["id"], f"workflow stage {index} id")
        if stage_id in stages:
            raise WorkflowError(
                "workflow_identity_conflict", f"duplicate workflow stage: {stage_id}"
            )
        artifact_schema = _nonempty_string(
            record["artifact_schema"], f"workflow stage {stage_id} artifact schema"
        )
        if artifact_schema not in available_schemas:
            raise WorkflowError(
                "workflow_schema_unknown",
                f"workflow stage {stage_id} names unknown schema: {artifact_schema}",
            )
        gate = _parse_gate(record["gate"], f"workflow stage {stage_id}")
        needs = _identifier_list(record["needs"], f"workflow stage {stage_id} needs")
        group_value = record["concurrency_group"]
        group = (
            None
            if group_value is None
            else _identifier(group_value, f"workflow stage {stage_id} concurrency group")
        )
        transitions = _parse_transitions(
            record["transitions"], f"workflow stage {stage_id}"
        )
        _validate_gate_binding(
            gate=gate,
            artifact_schema=artifact_schema,
            transitions=transitions,
            context=f"workflow stage {stage_id}",
        )
        stages[stage_id] = StageDefinition(
            id=stage_id,
            role=_identifier(record["role"], f"workflow stage {stage_id} role"),
            template=_identifier(
                record["template"], f"workflow stage {stage_id} template"
            ),
            artifact_schema=artifact_schema,
            gate=gate,
            needs=needs,
            concurrency_group=group,
            transitions=transitions,
        )
    return stages


def _parse_concurrency(value: Any) -> dict[str, ConcurrencyDefinition]:
    records = _list(value, "workflow concurrency")
    groups: dict[str, ConcurrencyDefinition] = {}
    for index, raw in enumerate(records):
        record = _mapping(raw, f"workflow concurrency {index}")
        _exact_fields(
            record,
            required={
                "id",
                "members",
                "ready_when",
                "complete_when",
                "gate",
                "transitions",
            },
            context=f"workflow concurrency {index}",
        )
        group_id = _identifier(record["id"], f"workflow concurrency {index} id")
        if group_id in groups:
            raise WorkflowError(
                "workflow_identity_conflict",
                f"duplicate workflow concurrency group: {group_id}",
            )
        ready_when = _nonempty_string(
            record["ready_when"], f"workflow concurrency {group_id} ready_when"
        )
        complete_when = _nonempty_string(
            record["complete_when"],
            f"workflow concurrency {group_id} complete_when",
        )
        if ready_when != "all_members_ready" or complete_when != "all_members_terminal":
            raise WorkflowError(
                "workflow_primitive_unknown",
                f"workflow concurrency {group_id} uses unsupported barrier primitives",
            )
        gate = _parse_gate(record["gate"], f"workflow concurrency {group_id}")
        transitions = _parse_transitions(
            record["transitions"], f"workflow concurrency {group_id}"
        )
        _validate_gate_binding(
            gate=gate,
            artifact_schema=None,
            transitions=transitions,
            context=f"workflow concurrency {group_id}",
        )
        groups[group_id] = ConcurrencyDefinition(
            id=group_id,
            members=_nonempty_identifier_list(
                record["members"], f"workflow concurrency {group_id} members"
            ),
            ready_when=ready_when,
            complete_when=complete_when,
            gate=gate,
            transitions=transitions,
        )
    return groups


def _parse_counters(value: Any) -> dict[str, CounterDefinition]:
    records = _mapping(value, "workflow counters")
    counters: dict[str, CounterDefinition] = {}
    for raw_name, raw in records.items():
        name = _identifier(raw_name, "workflow counter name")
        record = _mapping(raw, f"workflow counter {name}")
        _exact_fields(
            record,
            required={"initial", "maximum"},
            context=f"workflow counter {name}",
        )
        initial = record["initial"]
        maximum = record["maximum"]
        if (
            type(initial) is not int
            or type(maximum) is not int
            or initial < 0
            or maximum < 1
            or initial >= maximum
        ):
            raise WorkflowError(
                "workflow_counter_invalid",
                f"workflow counter {name} must have 0 <= initial < maximum",
            )
        counters[name] = CounterDefinition(initial=initial, maximum=maximum)
    return counters


def _parse_escalation_targets(value: Any) -> dict[str, str]:
    records = _mapping(value, "workflow escalation targets")
    targets: dict[str, str] = {}
    for raw_name, raw in records.items():
        name = _identifier(raw_name, "workflow escalation target name")
        record = _mapping(raw, f"workflow escalation target {name}")
        _exact_fields(
            record,
            required={"run_state"},
            context=f"workflow escalation target {name}",
        )
        targets[name] = _identifier(
            record["run_state"], f"workflow escalation target {name} run state"
        )
    return targets


def _parse_transitions(value: Any, context: str) -> Mapping[str, TransitionDefinition]:
    records = _mapping(value, f"{context} transitions")
    if not records:
        raise WorkflowError(
            "workflow_invalid", f"{context} transitions must not be empty"
        )
    transitions: dict[str, TransitionDefinition] = {}
    for raw_result, raw in records.items():
        result = _identifier(raw_result, f"{context} transition result")
        record = _mapping(raw, f"{context} transition {result}")
        _exact_fields(
            record,
            required={"target", "counter"},
            context=f"{context} transition {result}",
        )
        target = _nonempty_string(
            record["target"], f"{context} transition {result} target"
        )
        counter_value = record["counter"]
        counter = (
            None
            if counter_value is None
            else _identifier(counter_value, f"{context} transition {result} counter")
        )
        transitions[result] = TransitionDefinition(target=target, counter=counter)
    return MappingProxyType(transitions)


def _validate_reference_closure(
    *,
    stages: Mapping[str, StageDefinition],
    concurrency: Mapping[str, ConcurrencyDefinition],
    counters: Mapping[str, CounterDefinition],
    escalation_targets: Mapping[str, str],
) -> None:
    collisions = set(stages) & set(concurrency)
    if collisions:
        raise WorkflowError(
            "workflow_identity_conflict",
            "stage and concurrency identities collide: "
            + ", ".join(sorted(collisions)),
        )
    for stage in stages.values():
        for need in stage.needs:
            if need not in stages or need == stage.id:
                raise WorkflowError(
                    "workflow_reference_invalid",
                    f"workflow stage {stage.id} has invalid dependency: {need}",
                )
        if stage.concurrency_group is not None:
            group = concurrency.get(stage.concurrency_group)
            if group is None or stage.id not in group.members:
                raise WorkflowError(
                    "workflow_reference_invalid",
                    f"workflow stage {stage.id} has an open concurrency reference",
                )
    for group in concurrency.values():
        for member in group.members:
            stage = stages.get(member)
            if stage is None or stage.concurrency_group != group.id:
                raise WorkflowError(
                    "workflow_reference_invalid",
                    f"workflow concurrency {group.id} has invalid member: {member}",
                )
    for node in (*stages.values(), *concurrency.values()):
        for transition in node.transitions.values():
            _validate_transition_target(
                transition.target,
                source=node,
                stages=stages,
                concurrency=concurrency,
                escalation_targets=escalation_targets,
            )
            if transition.counter is not None and transition.counter not in counters:
                raise WorkflowError(
                    "workflow_reference_invalid",
                    f"workflow node {node.id} names unknown counter: {transition.counter}",
                )


def _validate_transition_target(
    target: str,
    *,
    source: StageDefinition | ConcurrencyDefinition,
    stages: Mapping[str, StageDefinition],
    concurrency: Mapping[str, ConcurrencyDefinition],
    escalation_targets: Mapping[str, str],
) -> None:
    if target in stages or target in _TERMINAL_TARGETS:
        if target == "$human_required" and "human_required" not in escalation_targets:
            raise WorkflowError(
                "workflow_reference_invalid",
                "human-required transition has no escalation target",
            )
        return
    for prefix in ("$concurrency:", "$join:"):
        if target.startswith(prefix):
            group = target.removeprefix(prefix)
            definition = concurrency.get(group)
            if definition is not None:
                if prefix == "$join:" and (
                    not isinstance(source, StageDefinition)
                    or source.id not in definition.members
                ):
                    raise WorkflowError(
                        "workflow_reference_invalid",
                        f"workflow node {source.id} cannot join concurrency {group}",
                    )
                return
    raise WorkflowError(
        "workflow_reference_invalid", f"unknown workflow transition target: {target}"
    )


def _validate_reachability(
    *,
    initial_stage: str,
    stages: Mapping[str, StageDefinition],
    concurrency: Mapping[str, ConcurrencyDefinition],
) -> None:
    adjacency: dict[str, set[str]] = {
        **{stage_id: set() for stage_id in stages},
        **{group_id: set(group.members) for group_id, group in concurrency.items()},
    }
    for node in (*stages.values(), *concurrency.values()):
        for transition in node.transitions.values():
            target = _graph_target(transition.target, stages, concurrency)
            if target is not None:
                adjacency[node.id].add(target)

    reached: set[str] = set()
    pending = [initial_stage]
    while pending:
        node = pending.pop()
        if node in reached:
            continue
        reached.add(node)
        pending.extend(sorted(adjacency[node] - reached, reverse=True))
    unreachable = set(adjacency) - reached
    if unreachable:
        raise WorkflowError(
            "workflow_reference_invalid",
            "workflow graph contains unreachable nodes: "
            + ", ".join(sorted(unreachable)),
        )


def _reject_unbounded_cycles(
    *,
    stages: Mapping[str, StageDefinition],
    concurrency: Mapping[str, ConcurrencyDefinition],
) -> None:
    adjacency: dict[str, set[str]] = {
        **{stage_id: set() for stage_id in stages},
        **{group_id: set() for group_id in concurrency},
    }
    for node in (*stages.values(), *concurrency.values()):
        for transition in node.transitions.values():
            if transition.counter is not None:
                continue
            target = _graph_target(transition.target, stages, concurrency)
            if target is not None:
                adjacency[node.id].add(target)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise WorkflowError(
                "workflow_cycle_unbounded",
                "workflow graph contains a cycle without a bounded counter",
            )
        if node in visited:
            return
        visiting.add(node)
        for target in adjacency[node]:
            visit(target)
        visiting.remove(node)
        visited.add(node)

    for node in adjacency:
        visit(node)


def _graph_target(
    target: str,
    stages: Mapping[str, StageDefinition],
    concurrency: Mapping[str, ConcurrencyDefinition],
) -> str | None:
    if target in stages:
        return target
    for prefix in ("$concurrency:", "$join:"):
        if target.startswith(prefix):
            group = target.removeprefix(prefix)
            if group in concurrency:
                return group
    return None


def _parse_gate(value: Any, context: str) -> str:
    gate = _nonempty_string(value, f"{context} gate")
    if gate not in BUG_GATE_IDS:
        raise WorkflowError(
            "workflow_gate_unknown", f"{context} names unknown gate: {gate}"
        )
    return gate


def _validate_gate_binding(
    *,
    gate: str,
    artifact_schema: str | None,
    transitions: Mapping[str, TransitionDefinition],
    context: str,
) -> None:
    contract = BUG_GATE_CONTRACTS[gate]
    if contract.artifact_schema != artifact_schema:
        raise WorkflowError(
            "workflow_gate_invalid",
            f"{context} Gate does not match its Artifact schema",
        )
    results = frozenset(transitions)
    if results != contract.results:
        unknown = results - contract.results
        missing = contract.results - results
        details: list[str] = []
        if unknown:
            details.append("unknown results: " + ", ".join(sorted(unknown)))
        if missing:
            details.append("missing results: " + ", ".join(sorted(missing)))
        raise WorkflowError(
            "workflow_transition_invalid",
            f"{context} transitions do not match {gate}: " + "; ".join(details),
        )


def _exact_fields(
    value: Mapping[str, Any], *, required: set[str], context: str
) -> None:
    fields = set(value)
    if not all(isinstance(field, str) for field in fields):
        raise WorkflowError(
            "workflow_invalid", f"{context} field names must be strings"
        )
    unknown = fields - required
    if unknown:
        raise WorkflowError(
            "workflow_primitive_unknown",
            f"{context} contains unknown fields: {', '.join(sorted(unknown))}",
        )
    missing = required - fields
    if missing:
        raise WorkflowError(
            "workflow_missing_field",
            f"{context} is missing fields: {', '.join(sorted(missing))}",
        )


def _mapping(value: Any, context: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise WorkflowError("workflow_invalid", f"{context} must be a mapping")
    return value


def _list(value: Any, context: str) -> list[Any]:
    if not isinstance(value, list):
        raise WorkflowError("workflow_invalid", f"{context} must be a list")
    return value


def _nonempty_list(value: Any, context: str) -> list[Any]:
    records = _list(value, context)
    if not records:
        raise WorkflowError("workflow_invalid", f"{context} must not be empty")
    return records


def _nonempty_string(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value:
        raise WorkflowError(
            "workflow_invalid", f"{context} must be a non-empty string"
        )
    return value


def _identifier(value: Any, context: str) -> str:
    text = _nonempty_string(value, context)
    if _IDENTIFIER.fullmatch(text) is None:
        raise WorkflowError(
            "workflow_invalid", f"{context} must be a canonical identifier"
        )
    return text


def _identifier_list(value: Any, context: str) -> tuple[str, ...]:
    records = _list(value, context)
    identifiers = tuple(_identifier(item, context) for item in records)
    if len(set(identifiers)) != len(identifiers):
        raise WorkflowError(
            "workflow_identity_conflict", f"{context} contains duplicate values"
        )
    return identifiers


def _nonempty_identifier_list(value: Any, context: str) -> tuple[str, ...]:
    identifiers = _identifier_list(value, context)
    if not identifiers:
        raise WorkflowError("workflow_invalid", f"{context} must not be empty")
    return identifiers
