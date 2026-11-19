from __future__ import annotations

import unittest

from herdr_flow.herdr_connection import (
    HerdrConnection,
    HerdrConnectionError,
    HerdrProtocolError,
    HerdrRpcError,
)
from herdr_flow.herdr_fake_core import ScriptedCall, StrictFakeCore


class HerdrConnectionHandshakeTest(unittest.TestCase):
    def test_handshake_uses_monotonic_request_id_and_pinned_protocol_generation(
        self,
    ) -> None:
        fake = StrictFakeCore(
            [
                ScriptedCall(
                    method="hello",
                    params={"generation": 1, "framed": False},
                    result={
                        "generation": 1,
                        "version": "0.1.21",
                        "core": {"id": "core_fixture", "name": "fixture"},
                        "framed": False,
                        "methods": ["hello", "terminal.get"],
                        "features": [],
                    },
                )
            ]
        )

        with fake.connect() as connection:
            self.assertIsInstance(connection, HerdrConnection)
            welcome = connection.handshake()

        self.assertEqual(welcome.generation, 1)
        self.assertEqual(welcome.version, "0.1.21")
        self.assertEqual(welcome.core_id, "core_fixture")
        self.assertEqual(welcome.methods, ("hello", "terminal.get"))
        self.assertEqual(fake.received_request_ids, (1,))
        fake.assert_consumed()

    def test_rpc_error_preserves_core_facts_and_stable_kind(self) -> None:
        fake = StrictFakeCore(
            [
                ScriptedCall(
                    method="terminal.get",
                    params={"terminal": "t404"},
                    error={
                        "code": -32000,
                        "message": "not_found",
                        "data": {"kind": "not_found", "terminal": "t404"},
                    },
                )
            ]
        )

        with fake.connect() as connection:
            with self.assertRaises(HerdrRpcError) as raised:
                connection.call("terminal.get", {"terminal": "t404"})

        self.assertEqual(raised.exception.code, -32000)
        self.assertEqual(raised.exception.kind, "not_found")
        self.assertEqual(raised.exception.data["terminal"], "t404")
        fake.assert_consumed()

    def test_fake_core_rejects_extra_params_and_unscripted_interactions(self) -> None:
        fake = StrictFakeCore(
            [
                ScriptedCall(
                    method="terminal.get",
                    params={"terminal": "t1"},
                    result={"address": "t1"},
                )
            ]
        )

        with fake.connect() as connection:
            with self.assertRaises(HerdrConnectionError):
                connection.call("terminal.get", {"terminal": "t1", "unknown": True})

        with self.assertRaisesRegex(AssertionError, "unexpected params"):
            fake.assert_consumed()

    def test_plain_connection_rejects_a_core_that_forces_framed_mode(self) -> None:
        fake = StrictFakeCore(
            [
                ScriptedCall(
                    method="hello",
                    params={"generation": 1, "framed": False},
                    result={
                        "generation": 1,
                        "version": "0.1.21",
                        "core": {"id": "core_fixture", "name": "fixture"},
                        "framed": True,
                        "methods": ["hello"],
                        "features": ["framed"],
                    },
                )
            ]
        )

        with fake.connect() as connection:
            with self.assertRaises(HerdrProtocolError):
                connection.handshake()

        fake.assert_consumed()


if __name__ == "__main__":
    unittest.main()
