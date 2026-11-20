from __future__ import annotations

from pathlib import Path
import unittest

from herdr_flow.herdr_adapter import HerdrAdapter, HerdrAdapterError
from herdr_flow.herdr_fake_core import (
    ScriptedCall,
    ScriptedNotification,
    StrictFakeCore,
)


def _hello() -> ScriptedCall:
    return ScriptedCall(
        method="hello",
        params={"generation": 1, "framed": False},
        result={
            "generation": 1,
            "version": "0.1.21",
            "core": {"id": "core_fixture", "name": "fixture"},
            "framed": False,
            "methods": [
                "hello",
                "templates.list",
                "terminal.run",
                "terminal.list",
                "terminal.get",
                "terminal.read",
                "terminal.send",
                "terminal.wait",
                "terminal.interrupt",
                "terminal.kill",
                "terminal.label",
                "doc.get",
                "doc.set",
                "events.subscribe",
            ],
            "features": [],
        },
    )


def _terminal(*, sent: bool = True, started: bool | None = True) -> dict[str, object]:
    return {
        "address": "t7",
        "name": "hf_analysis_1",
        "template": "bug-analyzer",
        "parent": "t1",
        "labels": {
            "workflow": "bug-fix",
            "run": "r_example",
            "stage": "analysis",
            "attempt": "1",
        },
        "argv": ["bug-analyzer", "diagnose"],
        "cwd": "/workspace",
        "state": "live",
        "created_ms": 100,
        "screen": "exact",
        "cols": 200,
        "rows": 120,
        "status": {
            "state": "working",
            "kind": None,
            "msg": "analyzing",
            "progress": 35,
        },
        "turn": 0,
        "reported": True,
        "first_message": {
            "sent": sent,
            "started": started,
            "turn": 0 if sent else None,
            "reason": None if sent else "blocked",
        },
    }


class HerdrAdapterLaunchTest(unittest.TestCase):
    def test_raw_program_launch_never_creates_a_first_message(self) -> None:
        result = _terminal()
        result["template"] = None
        result["argv"] = ["/provider/traecli", "--no-daemon"]
        result.pop("first_message")
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.run",
                    params={
                        "argv": ["/provider/traecli", "--no-daemon"],
                        "cwd": "/workspace",
                        "env": {"TERM": "xterm-256color"},
                        "labels": {"probe": "readiness"},
                        "name": "hf-ready-current",
                        "wait": False,
                    },
                    result=result,
                ),
            ]
        )

        with fake.connect() as connection:
            terminal = HerdrAdapter.open(connection).run_program(
                argv=("/provider/traecli", "--no-daemon"),
                cwd=Path("/workspace"),
                name="hf-ready-current",
                parent=None,
                labels={"probe": "readiness"},
                environment={"TERM": "xterm-256color"},
            )

        self.assertEqual(terminal.address, "t7")
        self.assertTrue(terminal.reported)
        self.assertEqual(fake.received_request_ids, (1, 2))
        fake.assert_consumed()

    def test_preflight_and_template_launch_return_exact_terminal_and_delivery_facts(
        self,
    ) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="templates.list",
                    params={},
                    result={
                        "templates": [
                            {
                                "name": "bug-analyzer",
                                "description": "Analyze one bug",
                                "command": "herdr-flow agent launch --role analyzer",
                            }
                        ]
                    },
                ),
                ScriptedCall(
                    method="terminal.run",
                    params={
                        "argv": ["bug-analyzer", "diagnose"],
                        "cwd": "/workspace",
                        "labels": {
                            "workflow": "bug-fix",
                            "run": "r_example",
                            "stage": "analysis",
                            "attempt": "1",
                        },
                        "name": "hf_analysis_1",
                        "parent": "t1",
                        "wait": False,
                    },
                    result=_terminal(),
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            template = adapter.require_template("bug-analyzer")
            launch = adapter.run_template(
                template="bug-analyzer",
                task="diagnose",
                cwd=Path("/workspace"),
                name="hf_analysis_1",
                parent="t1",
                labels={
                    "workflow": "bug-fix",
                    "run": "r_example",
                    "stage": "analysis",
                    "attempt": "1",
                },
            )

        self.assertEqual(template.command, "herdr-flow agent launch --role analyzer")
        self.assertEqual(launch.terminal.address, "t7")
        self.assertEqual(launch.terminal.status, "working")
        self.assertTrue(launch.first_message.sent)
        self.assertTrue(launch.first_message.started)
        fake.assert_consumed()

    def test_unsent_first_message_is_a_fact_preserving_error_and_is_not_replayed(
        self,
    ) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.run",
                    params={
                        "argv": ["bug-analyzer", "diagnose"],
                        "cwd": "/workspace",
                        "labels": {},
                        "name": "hf_analysis_1",
                        "wait": False,
                    },
                    result=_terminal(sent=False, started=None),
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            with self.assertRaises(HerdrAdapterError) as raised:
                adapter.run_template(
                    template="bug-analyzer",
                    task="diagnose",
                    cwd=Path("/workspace"),
                    name="hf_analysis_1",
                    parent=None,
                    labels={},
                )

        self.assertEqual(raised.exception.reason_code, "first_message_not_sent")
        self.assertEqual(raised.exception.facts["address"], "t7")
        self.assertEqual(raised.exception.facts["first_message"]["reason"], "blocked")
        self.assertEqual(fake.received_request_ids, (1, 2))
        fake.assert_consumed()

    def test_unstarted_first_message_is_rejected_even_when_core_reports_sent(
        self,
    ) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.run",
                    params={
                        "argv": ["bug-analyzer", "diagnose"],
                        "cwd": "/workspace",
                        "labels": {},
                        "name": "hf_analysis_1",
                        "wait": False,
                    },
                    result=_terminal(sent=True, started=False),
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            with self.assertRaises(HerdrAdapterError) as raised:
                adapter.run_template(
                    template="bug-analyzer",
                    task="diagnose",
                    cwd=Path("/workspace"),
                    name="hf_analysis_1",
                    parent=None,
                    labels={},
                )

        self.assertEqual(raised.exception.reason_code, "first_message_not_started")
        self.assertTrue(raised.exception.facts["first_message"]["sent"])
        self.assertFalse(raised.exception.facts["first_message"]["started"])
        fake.assert_consumed()

    def test_missing_or_malformed_first_message_preserves_created_terminal(self) -> None:
        for case in ("missing", "malformed"):
            with self.subTest(case=case):
                result = _terminal()
                if case == "missing":
                    result.pop("first_message")
                    expected_reason = "first_message_not_sent"
                else:
                    result["first_message"] = {
                        "sent": True,
                        "started": "unknown",
                        "turn": 0,
                        "reason": None,
                    }
                    expected_reason = "protocol_invalid"
                fake = StrictFakeCore(
                    [
                        _hello(),
                        ScriptedCall(
                            method="terminal.run",
                            params={
                                "argv": ["bug-analyzer", "diagnose"],
                                "cwd": "/workspace",
                                "labels": {},
                                "name": "hf_analysis_1",
                                "wait": False,
                            },
                            result=result,
                        ),
                    ]
                )

                with fake.connect() as connection:
                    with self.assertRaises(HerdrAdapterError) as raised:
                        HerdrAdapter.open(connection).run_template(
                            template="bug-analyzer",
                            task="diagnose",
                            cwd=Path("/workspace"),
                            name="hf_analysis_1",
                            parent=None,
                            labels={},
                        )

                self.assertEqual(raised.exception.reason_code, expected_reason)
                self.assertEqual(raised.exception.facts["address"], "t7")
                self.assertEqual(raised.exception.facts["name"], "hf_analysis_1")
                self.assertIn("first_message", raised.exception.facts)
                fake.assert_consumed()

    def test_launch_unavailable_preserves_core_kind_and_facts(self) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.run",
                    params={
                        "argv": ["bug-analyzer", "diagnose"],
                        "cwd": "/workspace",
                        "labels": {},
                        "name": "hf_analysis_1",
                        "wait": False,
                    },
                    error={
                        "code": -32000,
                        "message": "no holder",
                        "data": {"kind": "unavailable", "detail": "holder missing"},
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            with self.assertRaises(HerdrAdapterError) as raised:
                adapter.run_template(
                    template="bug-analyzer",
                    task="diagnose",
                    cwd=Path("/workspace"),
                    name="hf_analysis_1",
                    parent=None,
                    labels={},
                )

        self.assertEqual(raised.exception.reason_code, "launch_unavailable")
        self.assertEqual(raised.exception.facts["kind"], "unavailable")
        self.assertEqual(raised.exception.facts["detail"], "holder missing")
        fake.assert_consumed()


class HerdrAdapterDocumentTest(unittest.TestCase):
    def test_document_updates_use_the_read_version_and_surface_stale_conflict(
        self,
    ) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="doc.get",
                    params={"name": "hf_r_example"},
                    result={"value": {"phase": "analysis"}, "version": 3},
                ),
                ScriptedCall(
                    method="doc.set",
                    params={
                        "name": "hf_r_example",
                        "value": {"phase": "testing"},
                        "version": 3,
                    },
                    result={"version": 4},
                ),
                ScriptedCall(
                    method="doc.set",
                    params={
                        "name": "hf_r_example",
                        "value": {"phase": "done"},
                        "version": 3,
                    },
                    error={
                        "code": -32000,
                        "message": "conflict",
                        "data": {"kind": "conflict", "current": 4},
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            document = adapter.get_document("hf_r_example")
            next_version = adapter.compare_and_swap_document(
                "hf_r_example",
                expected_version=document.version,
                value={"phase": "testing"},
            )
            with self.assertRaises(HerdrAdapterError) as raised:
                adapter.compare_and_swap_document(
                    "hf_r_example", expected_version=3, value={"phase": "done"}
                )

        self.assertEqual(document.value, {"phase": "analysis"})
        self.assertEqual(next_version, 4)
        self.assertEqual(raised.exception.reason_code, "document_conflict")
        self.assertEqual(raised.exception.facts["current"], 4)
        fake.assert_consumed()


class HerdrAdapterTerminalObservationTest(unittest.TestCase):
    def test_get_list_and_read_preserve_structured_terminal_facts(self) -> None:
        listed = _terminal()
        listed["address"] = "t8"
        listed["name"] = "hf_analysis_2"
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.get",
                    params={"terminal": "t7"},
                    result=_terminal(),
                ),
                ScriptedCall(
                    method="terminal.list",
                    params={
                        "all": True,
                        "labels": {"run": "r_example", "stage": "analysis"},
                    },
                    result={
                        "terminals": [_terminal(), listed],
                        "hidden_finished": 2,
                        "machines": [],
                    },
                ),
                ScriptedCall(
                    method="terminal.read",
                    params={"lines": 40, "terminal": "t7"},
                    result={
                        "text": "analysis evidence\n",
                        "complete": True,
                        "how": "history",
                        "why": None,
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            terminal = adapter.get_terminal("t7")
            listing = adapter.list_terminals(
                labels={"run": "r_example", "stage": "analysis"},
                include_finished=True,
            )
            output = adapter.read_terminal("t7", lines=40)

        self.assertEqual(terminal.address, "t7")
        self.assertEqual(terminal.status, "working")
        self.assertEqual(terminal.status_facts.message, "analyzing")
        self.assertEqual(terminal.status_facts.progress, 35)
        self.assertEqual([item.address for item in listing.terminals], ["t7", "t8"])
        self.assertEqual(listing.hidden_finished, 2)
        self.assertEqual(output.text, "analysis evidence\n")
        self.assertTrue(output.complete)
        self.assertEqual(output.how, "history")
        self.assertIsNone(output.why)
        fake.assert_consumed()

    def test_unique_terminal_binding_rejects_none_and_ambiguous_matches(self) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.list",
                    params={"all": True, "labels": {"run": "r_missing"}},
                    result={"terminals": [], "hidden_finished": 0, "machines": []},
                ),
                ScriptedCall(
                    method="terminal.list",
                    params={"all": True, "labels": {"run": "r_example"}},
                    result={
                        "terminals": [_terminal(), {**_terminal(), "address": "t8"}],
                        "hidden_finished": 0,
                        "machines": [],
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            with self.assertRaises(HerdrAdapterError) as missing:
                adapter.resolve_terminal({"run": "r_missing"})
            with self.assertRaises(HerdrAdapterError) as ambiguous:
                adapter.resolve_terminal({"run": "r_example"})

        self.assertEqual(missing.exception.reason_code, "terminal_lost")
        self.assertEqual(ambiguous.exception.reason_code, "ambiguous_terminal_binding")
        self.assertEqual(ambiguous.exception.facts["addresses"], ["t7", "t8"])
        fake.assert_consumed()

    def test_all_status_words_and_block_kinds_remain_typed_facts(self) -> None:
        terminals = []
        statuses = [
            ("idle", None),
            ("working", None),
            ("done", None),
            ("blocked", "permission"),
            ("blocked", "question"),
            ("blocked", "auth"),
            ("error", None),
        ]
        for index, (state, kind) in enumerate(statuses, start=1):
            terminal = _terminal()
            terminal["address"] = f"t{index}"
            terminal["status"] = {"state": state, "kind": kind}
            terminals.append(terminal)
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.list",
                    params={"all": False, "labels": {"run": "r_example"}},
                    result={
                        "terminals": terminals,
                        "hidden_finished": 0,
                        "machines": [],
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            listing = HerdrAdapter.open(connection).list_terminals(
                labels={"run": "r_example"}
            )

        self.assertEqual(
            [item.status for item in listing.terminals],
            [
                "idle",
                "working",
                "done",
                "blocked",
                "blocked",
                "blocked",
                "error",
            ],
        )
        self.assertEqual(
            [item.status_facts.kind for item in listing.terminals[3:6]],
            ["permission", "question", "auth"],
        )
        fake.assert_consumed()


class HerdrAdapterTerminalControlTest(unittest.TestCase):
    def test_send_wait_interrupt_label_and_kill_use_structured_results(self) -> None:
        finished = _terminal()
        finished.update(
            {
                "state": "finished",
                "status": None,
                "exit_code": 0,
                "reason": "killed",
            }
        )
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.send",
                    params={
                        "caller": "t1",
                        "force": False,
                        "if": "idle",
                        "terminal": "t7",
                        "text": "apply review feedback",
                        "wait": False,
                    },
                    result={"turn": 2, "started": True, "status": "idle", "wait": None},
                ),
                ScriptedCall(
                    method="terminal.wait",
                    params={"terminal": "t7", "timeout": 15.0},
                    result={
                        "terminal": "t7",
                        "ended": True,
                        "reason": "status",
                        "turn": 2,
                        "children": [],
                        "status": "done",
                        "exit_code": None,
                        "signal": None,
                        "from": None,
                    },
                ),
                ScriptedCall(
                    method="terminal.interrupt",
                    params={"terminal": "t7", "timeout": 10.0},
                    result={"outcome": "stopped", "key": "esc"},
                ),
                ScriptedCall(
                    method="terminal.label",
                    params={"labels": {"stage": "repair"}, "terminal": "t7"},
                    result=_terminal(),
                ),
                ScriptedCall(
                    method="terminal.kill",
                    params={"caller": "t1", "terminal": "t7"},
                    result=finished,
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            sent = adapter.send_terminal(
                "t7",
                "apply review feedback",
                caller="t1",
                expected_status="idle",
            )
            waited = adapter.wait_terminal("t7", timeout=15.0)
            interrupted = adapter.interrupt_terminal("t7", timeout=10.0)
            labeled = adapter.label_terminal("t7", {"stage": "repair"})
            killed = adapter.kill_terminal("t7", caller="t1")

        self.assertEqual(sent.turn, 2)
        self.assertTrue(sent.started)
        self.assertIsNone(sent.wait)
        self.assertEqual(waited.reason, "status")
        self.assertEqual(waited.status, "done")
        self.assertTrue(waited.ended)
        self.assertEqual(interrupted.outcome, "stopped")
        self.assertEqual(interrupted.key, "esc")
        self.assertEqual(labeled.address, "t7")
        self.assertEqual(killed.state, "finished")
        self.assertEqual(killed.reason, "killed")
        fake.assert_consumed()

    def test_wait_preserves_children_and_message_facts(self) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.wait",
                    params={"children": "any", "terminal": "t1"},
                    result={
                        "terminal": "t1",
                        "ended": True,
                        "reason": "children",
                        "turn": 4,
                        "children": [
                            {
                                "terminal": "t7",
                                "ended": True,
                                "reason": "message",
                                "turn": 2,
                                "children": [],
                                "from": "t8",
                                "status": "working",
                            }
                        ],
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            waited = adapter.wait_terminal("t1", children="any")

        self.assertEqual(waited.reason, "children")
        self.assertEqual(waited.children[0].reason, "message")
        self.assertEqual(waited.children[0].sender, "t8")
        fake.assert_consumed()

    def test_wait_preserves_output_timeout_not_started_exit_and_running_reasons(
        self,
    ) -> None:
        results = [
            {
                "terminal": "t7",
                "ended": True,
                "reason": "output",
                "turn": 2,
                "children": [],
                "status": "working",
            },
            {
                "terminal": "t7",
                "ended": False,
                "reason": "timeout",
                "turn": 2,
                "children": [],
                "status": "working",
            },
            {
                "terminal": "t7",
                "ended": True,
                "reason": "not_started",
                "turn": 2,
                "children": [],
                "status": "idle",
            },
            {
                "terminal": "t7",
                "ended": True,
                "reason": "exit",
                "turn": 2,
                "children": [],
                "exit_code": 17,
            },
            {
                "terminal": "t7",
                "ended": False,
                "reason": "running",
                "turn": 2,
                "children": [],
                "status": "working",
            },
        ]
        fake = StrictFakeCore(
            [
                _hello(),
                *[
                    ScriptedCall(
                        method="terminal.wait",
                        params={"terminal": "t7"},
                        result=result,
                    )
                    for result in results
                ],
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            waited = [adapter.wait_terminal("t7") for _ in results]

        self.assertEqual(
            [result.reason for result in waited],
            ["output", "timeout", "not_started", "exit", "running"],
        )
        self.assertFalse(waited[1].ended)
        self.assertEqual(waited[3].exit_code, 17)
        fake.assert_consumed()

    def test_blocked_cancelled_and_lost_errors_are_normalized_with_core_facts(
        self,
    ) -> None:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="terminal.send",
                    params={
                        "force": False,
                        "terminal": "t7",
                        "text": "continue",
                        "wait": False,
                    },
                    error={
                        "code": -32000,
                        "message": "blocked",
                        "data": {"kind": "blocked", "status": "blocked"},
                    },
                ),
                ScriptedCall(
                    method="terminal.send",
                    params={
                        "force": False,
                        "terminal": "t7",
                        "text": "continue",
                        "wait": False,
                    },
                    error={
                        "code": -32000,
                        "message": "cancelled",
                        "data": {"kind": "cancelled", "draft": True},
                    },
                ),
                ScriptedCall(
                    method="terminal.get",
                    params={"terminal": "t404"},
                    error={
                        "code": -32000,
                        "message": "not found",
                        "data": {"kind": "not_found", "terminal": "t404"},
                    },
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            with self.assertRaises(HerdrAdapterError) as blocked:
                adapter.send_terminal("t7", "continue")
            with self.assertRaises(HerdrAdapterError) as cancelled:
                adapter.send_terminal("t7", "continue")
            with self.assertRaises(HerdrAdapterError) as lost:
                adapter.get_terminal("t404")

        self.assertEqual(blocked.exception.reason_code, "blocked")
        self.assertEqual(blocked.exception.facts["status"], "blocked")
        self.assertEqual(cancelled.exception.reason_code, "operation_cancelled")
        self.assertTrue(cancelled.exception.facts["draft"])
        self.assertEqual(lost.exception.reason_code, "terminal_lost")
        self.assertEqual(lost.exception.facts["terminal"], "t404")
        fake.assert_consumed()


class HerdrAdapterEventSubscriptionTest(unittest.TestCase):
    def test_snapshot_order_heartbeat_missed_replacement_and_late_events(self) -> None:
        replacement = _terminal()
        replacement["status"] = {"state": "blocked", "kind": "question"}
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="events.subscribe",
                    params={"labels": {"run": "r_example"}},
                    result={"channel": None, "seq": 10, "terminals": [_terminal()]},
                    notifications=(
                        ScriptedNotification("heartbeat", {"seq": 10}),
                        ScriptedNotification(
                            "event",
                            {
                                "seq": 11,
                                "type": "doc",
                                "data": {"name": "hf_r_example", "version": 4},
                            },
                        ),
                        ScriptedNotification(
                            "event",
                            {
                                "seq": 11,
                                "type": "doc",
                                "data": {"name": "duplicate", "version": 4},
                            },
                        ),
                        ScriptedNotification(
                            "event",
                            {
                                "seq": 12,
                                "type": "labels",
                                "data": {
                                    "terminal": "t7",
                                    "labels": {"stage": "repair"},
                                },
                            },
                        ),
                        ScriptedNotification(
                            "missed", {"seq": 15, "terminals": [replacement]}
                        ),
                        ScriptedNotification(
                            "event",
                            {"seq": 14, "type": "status", "data": {"terminal": "t7"}},
                        ),
                        ScriptedNotification(
                            "event",
                            {"seq": 16, "type": "turn", "data": {"terminal": "t7"}},
                        ),
                    ),
                ),
            ]
        )

        with fake.connect() as connection:
            adapter = HerdrAdapter.open(connection)
            observer = adapter.subscribe_events(labels={"run": "r_example"})
            initial = observer.snapshot
            updates = [observer.next_update() for _ in range(5)]

        self.assertEqual(initial.seq, 10)
        self.assertEqual(initial.terminals[0].address, "t7")
        self.assertEqual(observer.snapshot.seq, 15)
        self.assertEqual(
            [update.kind for update in updates],
            [
                "heartbeat",
                "event",
                "event",
                "missed",
                "event",
            ],
        )
        self.assertEqual([update.seq for update in updates], [10, 11, 12, 15, 16])
        self.assertEqual(updates[1].event_type, "doc")
        self.assertEqual(updates[3].terminals[0].status, "blocked")
        self.assertEqual(updates[3].terminals[0].status_facts.kind, "question")
        self.assertTrue(updates[3].replace_snapshot)
        fake.assert_consumed()

    def test_reconnect_starts_from_a_fresh_snapshot_and_cancel_closes_only_observer(
        self,
    ) -> None:
        first = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="events.subscribe",
                    params={"labels": {"run": "r_example"}},
                    result={"channel": None, "seq": 3, "terminals": [_terminal()]},
                ),
            ]
        )
        second_terminal = _terminal()
        second_terminal["turn"] = 7
        second = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="events.subscribe",
                    params={"labels": {"run": "r_example"}},
                    result={"channel": None, "seq": 20, "terminals": [second_terminal]},
                ),
            ]
        )

        with first.connect() as connection:
            observer = HerdrAdapter.open(connection).subscribe_events(
                labels={"run": "r_example"}
            )
            observer.cancel()
        with second.connect() as connection:
            replacement = HerdrAdapter.open(connection).subscribe_events(
                labels={"run": "r_example"}
            )
            replacement.cancel()

        self.assertEqual(observer.snapshot.seq, 3)
        self.assertEqual(replacement.snapshot.seq, 20)
        self.assertEqual(replacement.snapshot.terminals[0].turn, 7)
        first.assert_consumed()
        second.assert_consumed()

    def test_sequence_gap_and_disconnect_are_explicit_reconciliation_errors(
        self,
    ) -> None:
        gap = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="events.subscribe",
                    params={"labels": {}},
                    result={"channel": None, "seq": 10, "terminals": []},
                    notifications=(
                        ScriptedNotification(
                            "event",
                            {"seq": 12, "type": "doc", "data": {"name": "hf_gap"}},
                        ),
                    ),
                ),
            ]
        )
        disconnected = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="events.subscribe",
                    params={"labels": {}},
                    result={"channel": None, "seq": 20, "terminals": []},
                    disconnect_after=True,
                ),
            ]
        )

        with gap.connect() as connection:
            observer = HerdrAdapter.open(connection).subscribe_events(labels={})
            with self.assertRaises(HerdrAdapterError) as missed:
                observer.next_update()
        with disconnected.connect() as connection:
            observer = HerdrAdapter.open(connection).subscribe_events(labels={})
            with self.assertRaises(HerdrAdapterError) as closed:
                observer.next_update()

        self.assertEqual(missed.exception.reason_code, "observer_missed_events")
        self.assertEqual(missed.exception.facts["last_seq"], 10)
        self.assertEqual(missed.exception.facts["observed_seq"], 12)
        self.assertEqual(closed.exception.reason_code, "observer_disconnected")
        self.assertEqual(closed.exception.facts["last_seq"], 20)
        gap.assert_consumed()
        disconnected.assert_consumed()


if __name__ == "__main__":
    unittest.main()
