from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from herdr_flow.herdr_fake_core import (
    ScriptedCall,
    StrictFakeCore,
)
from herdr_flow.herdr_protocol import (
    PINNED_SCHEMA_SHA256,
    load_sanitized_core_trace,
    validate_notification_shape,
)


class StrictFakeCoreSchemaTest(unittest.TestCase):
    def test_script_rejects_unknown_methods_parameters_and_missing_required_values(
        self,
    ) -> None:
        with self.assertRaisesRegex(ValueError, "unknown Herdr method"):
            StrictFakeCore(
                [ScriptedCall(method="terminal.guess", params={}, result={})]
            )
        with self.assertRaisesRegex(ValueError, "unknown params"):
            StrictFakeCore(
                [
                    ScriptedCall(
                        method="doc.get",
                        params={"name": "hf_example", "overwrite": True},
                        result={"value": None, "version": 0},
                    )
                ]
            )
        with self.assertRaisesRegex(ValueError, "missing required params"):
            StrictFakeCore(
                [
                    ScriptedCall(
                        method="doc.set",
                        params={"name": "hf_example", "value": None},
                        result={"version": 1},
                    )
                ]
            )

    def test_sanitized_live_trace_matches_pinned_schema_and_notification_shapes(
        self,
    ) -> None:
        fixture_path = (
            Path(__file__).parent / "fixtures" / "herdr-core-0.1.21-events.json"
        )
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

        self.assertEqual(fixture["schema_sha256"], PINNED_SCHEMA_SHA256)
        self.assertTrue(fixture["sanitized"])
        for notification in fixture["notifications"]:
            validate_notification_shape(notification["method"], notification["params"])

    def test_sanitized_trace_loader_rejects_secret_and_host_path_drift(self) -> None:
        fixture_path = (
            Path(__file__).parent / "fixtures" / "herdr-core-0.1.21-events.json"
        )

        trace = load_sanitized_core_trace(fixture_path)

        self.assertEqual(trace.core_version, "0.1.21")
        self.assertEqual(trace.protocol_generation, 1)
        self.assertEqual(len(trace.notifications), 2)
        self.assertTrue(trace.trace_digest.startswith("sha256:"))

        malicious = json.loads(fixture_path.read_text(encoding="utf-8"))
        malicious["notifications"][0]["params"]["data"]["name"] = (
            "/Users/example/.config/provider-token"
        )
        with TemporaryDirectory() as temporary:
            drifted = Path(temporary) / "trace.json"
            drifted.write_text(json.dumps(malicious), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sensitive"):
                load_sanitized_core_trace(drifted)


if __name__ == "__main__":
    unittest.main()
