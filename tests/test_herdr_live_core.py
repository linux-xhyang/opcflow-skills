from __future__ import annotations

import os
from pathlib import Path
import shutil
import unittest

from herdr_flow.herdr_adapter import HerdrAdapter, HerdrAdapterError
from herdr_flow.herdr_live_core import IsolatedCoreHarness
from herdr_flow.herdr_protocol import PINNED_SCHEMA_SHA256


class IsolatedCoreHarnessTest(unittest.TestCase):
    def test_environment_and_status_emitter_are_private_and_credential_free(
        self,
    ) -> None:
        hc_path = shutil.which("hc") or "/missing/hc"
        harness = IsolatedCoreHarness(Path(hc_path))
        try:
            environment = harness.environment

            self.assertTrue(harness.session.startswith("hf4"))
            self.assertLessEqual(len(harness.session), 16)
            self.assertEqual(environment["HC_SESSION"], harness.session)
            self.assertTrue(Path(environment["HC_SOCKET"]).is_relative_to(harness.root))
            self.assertTrue(
                Path(environment["XDG_CONFIG_HOME"]).is_relative_to(harness.root)
            )
            self.assertFalse(
                any(
                    marker in key.upper()
                    for key in environment
                    for marker in ("TOKEN", "SECRET", "API_KEY", "PASSWORD")
                )
            )
            harness.prepare()
            self.assertTrue(harness.status_emitter_path.is_file())
            self.assertTrue(harness.status_template_path.is_file())
            self.assertIn("7501", harness.status_emitter_path.read_text())
        finally:
            root = harness.root
            harness.stop()

        self.assertFalse(root.exists())
        self.assertTrue(harness.teardown.holder_stopped)
        self.assertTrue(harness.teardown.root_removed)

    @unittest.skipUnless(
        os.environ.get("HERDR_FLOW_T3_LIVE") == "1",
        "set HERDR_FLOW_T3_LIVE=1 to run isolated live-Core acceptance",
    )
    def test_live_schema_document_event_and_complete_teardown(self) -> None:
        hc_path = shutil.which("hc")
        self.assertIsNotNone(hc_path)
        harness = IsolatedCoreHarness(Path(hc_path))
        root = harness.root

        with harness:
            self.assertEqual(harness.schema_sha256, PINNED_SCHEMA_SHA256)
            with harness.connect() as event_connection:
                observer = HerdrAdapter.open(event_connection).subscribe_events(
                    labels={}
                )
                with harness.connect() as document_connection:
                    documents = HerdrAdapter.open(document_connection)
                    document = documents.get_document("hf_t3_probe")
                    version = documents.compare_and_swap_document(
                        "hf_t3_probe",
                        expected_version=document.version,
                        value={"phase": "analysis"},
                    )
                update = observer.next_update()
                observer.cancel()

            self.assertEqual(version, document.version + 1)
            self.assertEqual(update.kind, "event")
            self.assertEqual(update.event_type, "doc")
            self.assertEqual(update.data["name"], "hf_t3_probe")
            self.assertTrue(harness.socket_path.exists())

        self.assertFalse(root.exists())
        self.assertTrue(harness.teardown.stop_confirmed)
        self.assertTrue(harness.teardown.socket_removed)
        self.assertTrue(harness.teardown.root_removed)

    @unittest.skipUnless(
        os.environ.get("HERDR_FLOW_T3_LIVE") == "1",
        "set HERDR_FLOW_T3_LIVE=1 to run isolated live-Core acceptance",
    )
    def test_live_observer_disconnect_reconnects_with_fresh_snapshot(self) -> None:
        hc_path = shutil.which("hc")
        self.assertIsNotNone(hc_path)
        harness = IsolatedCoreHarness(Path(hc_path))

        with harness:
            first_connection = harness.connect()
            first_observer = HerdrAdapter.open(first_connection).subscribe_events(
                labels={}
            )
            first_snapshot_seq = first_observer.snapshot.seq

            first_connection.close()
            with self.assertRaises(HerdrAdapterError) as disconnected:
                first_observer.next_update()
            self.assertEqual(
                disconnected.exception.reason_code, "observer_disconnected"
            )
            self.assertEqual(
                disconnected.exception.facts["last_seq"], first_snapshot_seq
            )

            with harness.connect() as reconnected_connection:
                reconnected = HerdrAdapter.open(
                    reconnected_connection
                ).subscribe_events(labels={})
                fresh_snapshot_seq = reconnected.snapshot.seq

                with harness.connect() as document_connection:
                    documents = HerdrAdapter.open(document_connection)
                    document = documents.get_document("hf_t3_reconnect_probe")
                    version = documents.compare_and_swap_document(
                        "hf_t3_reconnect_probe",
                        expected_version=document.version,
                        value={"phase": "reconnected"},
                    )

                update = reconnected.next_update()
                reconnected.cancel()

            self.assertGreaterEqual(fresh_snapshot_seq, first_snapshot_seq)
            self.assertEqual(version, document.version + 1)
            self.assertEqual(update.kind, "event")
            self.assertEqual(update.event_type, "doc")
            self.assertEqual(update.data["name"], "hf_t3_reconnect_probe")
            self.assertGreater(update.seq, fresh_snapshot_seq)

        self.assertTrue(harness.teardown.stop_confirmed)
        self.assertTrue(harness.teardown.socket_removed)
        self.assertTrue(harness.teardown.root_removed)

    @unittest.skipUnless(
        os.environ.get("HERDR_FLOW_T3_LIVE") == "1",
        "set HERDR_FLOW_T3_LIVE=1 to run isolated live-Core acceptance",
    )
    def test_live_status_emitter_launch_wait_and_terminal_teardown(self) -> None:
        hc_path = shutil.which("hc")
        self.assertIsNotNone(hc_path)
        harness = IsolatedCoreHarness(Path(hc_path))

        with harness:
            with harness.connect() as connection:
                adapter = HerdrAdapter.open(connection)
                template = adapter.require_template("hf-status")
                launch = adapter.run_template(
                    template="hf-status",
                    task="analyze fixture",
                    cwd=harness.root,
                    name="hf_t3_status",
                    parent=None,
                    labels={
                        "workflow": "t3",
                        "run": "r_probe",
                        "stage": "analysis",
                    },
                )
                waited = adapter.wait_terminal(launch.terminal.address, timeout=5.0)
                terminal = adapter.get_terminal(launch.terminal.address)
                adapter.kill_terminal(launch.terminal.address)

            self.assertEqual(template.name, "hf-status")
            self.assertTrue(launch.first_message.sent)
            self.assertTrue(launch.first_message.started)
            self.assertEqual(waited.reason, "status")
            self.assertGreaterEqual(waited.turn, 1)
            self.assertTrue(terminal.reported)
            self.assertIn(terminal.status, {"done", "idle"})

        self.assertTrue(harness.teardown.stop_confirmed)
        self.assertTrue(harness.teardown.holder_stopped)
        self.assertTrue(harness.teardown.root_removed)


if __name__ == "__main__":
    unittest.main()
