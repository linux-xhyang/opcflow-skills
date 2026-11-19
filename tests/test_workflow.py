from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import unittest

from herdr_flow.configuration import WorkflowSource
from herdr_flow.identities import SemanticVersion
from herdr_flow.workflow import WorkflowDefinition, WorkflowError


BUG_SCHEMA_VERSIONS = frozenset(
    {
        "analysis@1.0",
        "change@1.0",
        "review@1.0",
        "test@1.0",
        "commit@1.0",
        "repair-change@1.0",
        "feedback-bundle@1.0",
        "bug-result@1.0",
    }
)


class WorkflowDefinitionTest(unittest.TestCase):
    def test_bug_workflow_parses_to_one_closed_static_graph(self) -> None:
        workflow = WorkflowDefinition.parse(
            bug_workflow_source(), available_schemas=BUG_SCHEMA_VERSIONS
        )

        self.assertEqual(workflow.identity, "bug-fix@1.0.0")
        self.assertEqual(workflow.initial_stage, "analysis")
        self.assertEqual(
            tuple(workflow.stages),
            ("analysis", "fix", "review", "test", "commit"),
        )
        self.assertEqual(workflow.ready_stages({}), ("analysis",))
        self.assertEqual(
            workflow.ready_stages({"analysis": "succeeded"}), ("fix",)
        )
        self.assertEqual(
            workflow.ready_stages(
                {"analysis": "succeeded", "fix": "succeeded"}
            ),
            ("review", "test"),
        )
        self.assertEqual(
            workflow.transition("analysis", "ready_for_fix").target,
            "fix",
        )
        self.assertEqual(
            workflow.transition("test", "retry_test").target,
            "$join:validation",
        )
        self.assertEqual(workflow.counters["format_repair"].maximum, 1)
        self.assertEqual(workflow.counters["environment_retry"].maximum, 1)
        self.assertEqual(workflow.counters["repair_cycle"].maximum, 2)

    def test_workflow_rejects_unknown_primitives_and_open_references(self) -> None:
        base = bug_workflow_source()
        mutations: tuple[tuple[str, object], ...] = (
            (
                "unknown root field",
                lambda value: value["definition"].update({"expression": "true"}),
            ),
            (
                "unknown gate",
                lambda value: value["definition"]["stages"][0].update(
                    {"gate": "prompt-evaluator@1"}
                ),
            ),
            (
                "unknown schema",
                lambda value: value["definition"]["stages"][0].update(
                    {"artifact_schema": "analysis@2.0"}
                ),
            ),
            (
                "gate and schema mismatch",
                lambda value: value["definition"]["stages"][0].update(
                    {"gate": "review@1"}
                ),
            ),
            (
                "agent-authored transition result",
                lambda value: rename_transition(
                    value["definition"]["stages"][0]["transitions"],
                    "ready_for_fix",
                    "agent_says_ok",
                ),
            ),
            (
                "unknown transition target",
                lambda value: value["definition"]["stages"][0][
                    "transitions"
                ]["ready_for_fix"].update({"target": "missing"}),
            ),
            (
                "unbounded cycle",
                lambda value: value["definition"]["concurrency"][0][
                    "transitions"
                ]["repair_required"].update({"counter": None}),
            ),
            (
                "stage and barrier identity collision",
                lambda value: value["definition"]["concurrency"][0].update(
                    {"id": "fix"}
                ),
            ),
            (
                "non-member join",
                lambda value: value["definition"]["stages"][0][
                    "transitions"
                ]["ready_for_fix"].update({"target": "$join:validation"}),
            ),
            (
                "escalation target remapped to success",
                lambda value: value["definition"]["escalation_targets"][
                    "human_required"
                ].update({"run_state": "succeeded"}),
            ),
        )
        for label, mutate in mutations:
            with self.subTest(label=label):
                record = {
                    "schema_version": base.schema_version,
                    "id": base.id,
                    "version": str(base.version),
                    "definition": deepcopy(base.definition),
                }
                mutate(record)
                source = replace(base, definition=record["definition"])
                with self.assertRaises(WorkflowError):
                    WorkflowDefinition.parse(
                        source, available_schemas=BUG_SCHEMA_VERSIONS
                    )

        with self.subTest(label="unsupported workflow minor version"):
            with self.assertRaises(WorkflowError):
                WorkflowDefinition.parse(
                    replace(base, version=SemanticVersion.parse("1.0.1")),
                    available_schemas=BUG_SCHEMA_VERSIONS,
                )

        with self.subTest(label="unreachable stage"):
            definition = deepcopy(base.definition)
            orphan = deepcopy(definition["stages"][0])
            orphan.update(
                {
                    "id": "orphan",
                    "needs": [],
                    "transitions": {
                        "run_succeeded": {
                            "target": "$succeeded",
                            "counter": None,
                        }
                    },
                }
            )
            definition["stages"].append(orphan)
            with self.assertRaises(WorkflowError):
                WorkflowDefinition.parse(
                    replace(base, definition=definition),
                    available_schemas=BUG_SCHEMA_VERSIONS,
                )

    def test_concurrency_readiness_waits_for_the_entire_declared_barrier(self) -> None:
        source = bug_workflow_source()
        definition = deepcopy(source.definition)
        definition["stages"][3]["needs"] = ["analysis"]
        workflow = WorkflowDefinition.parse(
            replace(source, definition=definition),
            available_schemas=BUG_SCHEMA_VERSIONS,
        )

        self.assertEqual(
            workflow.ready_stages({"analysis": "succeeded"}),
            ("fix",),
        )
        self.assertEqual(
            workflow.ready_stages(
                {"analysis": "succeeded", "fix": "succeeded"}
            ),
            ("review", "test"),
        )


def bug_workflow_source() -> WorkflowSource:
    def transition(target: str, counter: str | None = None) -> dict[str, object]:
        return {"target": target, "counter": counter}

    definition = {
        "initial_stage": "analysis",
        "stages": [
            {
                "id": "analysis",
                "role": "analyzer",
                "template": "bug-analyzer",
                "artifact_schema": "analysis@1.0",
                "gate": "analysis@1",
                "needs": [],
                "concurrency_group": None,
                "transitions": {
                    "ready_for_fix": transition("fix"),
                    "human_required": transition("$human_required"),
                },
            },
            {
                "id": "fix",
                "role": "developer",
                "template": "bug-developer",
                "artifact_schema": "change@1.0",
                "gate": "change@1",
                "needs": ["analysis"],
                "concurrency_group": None,
                "transitions": {
                    "ready_for_validation": transition("$concurrency:validation"),
                    "human_required": transition("$human_required"),
                },
            },
            {
                "id": "review",
                "role": "reviewer",
                "template": "bug-reviewer",
                "artifact_schema": "review@1.0",
                "gate": "review@1",
                "needs": ["fix"],
                "concurrency_group": "validation",
                "transitions": {
                    "passed": transition("$join:validation"),
                    "repair_required": transition("$join:validation"),
                    "human_required": transition("$join:validation"),
                },
            },
            {
                "id": "test",
                "role": "tester",
                "template": "bug-tester",
                "artifact_schema": "test@1.0",
                "gate": "test@1",
                "needs": ["fix"],
                "concurrency_group": "validation",
                "transitions": {
                    "passed": transition("$join:validation"),
                    "repair_required": transition("$join:validation"),
                    "retry_test": transition("$join:validation"),
                    "human_required": transition("$join:validation"),
                },
            },
            {
                "id": "commit",
                "role": "committer",
                "template": "bug-committer",
                "artifact_schema": "commit@1.0",
                "gate": "commit@1",
                "needs": ["review", "test"],
                "concurrency_group": None,
                "transitions": {
                    "run_succeeded": transition("$succeeded"),
                    "human_required": transition("$human_required"),
                },
            },
        ],
        "concurrency": [
            {
                "id": "validation",
                "members": ["review", "test"],
                "ready_when": "all_members_ready",
                "complete_when": "all_members_terminal",
                "gate": "validation-join@1",
                "transitions": {
                    "ready_for_commit": transition("commit"),
                    "repair_required": transition("fix", "repair_cycle"),
                    "retry_test": transition("test", "environment_retry"),
                    "human_required": transition("$human_required"),
                },
            }
        ],
        "counters": {
            "format_repair": {"initial": 0, "maximum": 1},
            "environment_retry": {"initial": 0, "maximum": 1},
            "repair_cycle": {"initial": 0, "maximum": 2},
        },
        "escalation_targets": {
            "human_required": {"run_state": "human_required"}
        },
    }
    return WorkflowSource(
        id="bug-fix",
        version=SemanticVersion.parse("1.0.0"),
        schema_version="herdr-flow.workflow-source@1",
        definition=definition,
    )


def rename_transition(
    transitions: dict[str, object], previous: str, replacement: str
) -> None:
    transitions[replacement] = transitions.pop(previous)


if __name__ == "__main__":
    unittest.main()
