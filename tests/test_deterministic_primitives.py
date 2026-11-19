from __future__ import annotations

import random
import unittest

from herdr_flow.canonical import (
    CANONICAL_JSON_VERSION,
    CanonicalJsonError,
    canonical_json_bytes,
)
from herdr_flow.digests import Sha256Digest, canonical_sha256
from herdr_flow.identities import ExitCode, OperationId, ReasonCode, SemanticVersion


class CanonicalJsonTest(unittest.TestCase):
    def test_canonical_contract_has_a_versioned_identity(self) -> None:
        self.assertEqual(CANONICAL_JSON_VERSION, "canonical-json@1")

    def test_mapping_order_and_unicode_have_one_canonical_encoding(self) -> None:
        value = {
            "z": [3, {"β": "雪"}],
            "a": {"t": True, "n": None},
        }

        self.assertEqual(
            canonical_json_bytes(value),
            b'{"a":{"n":null,"t":true},"z":[3,{"\xce\xb2":"\xe9\x9b\xaa"}]}',
        )

    def test_values_outside_the_declared_json_domain_are_rejected(self) -> None:
        invalid_values = (
            {1: "integer key"},
            (1, 2),
            b"bytes",
            float("nan"),
            float("inf"),
            float("-inf"),
        )

        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(CanonicalJsonError):
                    canonical_json_bytes(value)  # type: ignore[arg-type]

    def test_non_unicode_scalar_strings_fail_with_the_contract_error(self) -> None:
        random_source = random.Random(20261116)

        for _ in range(16):
            surrogate = chr(random_source.randrange(0xD800, 0xE000))
            with self.subTest(codepoint=ord(surrogate)):
                with self.assertRaises(CanonicalJsonError):
                    canonical_json_bytes({"value": surrogate})

    def test_recursive_containers_fail_with_the_contract_error(self) -> None:
        recursive: list[object] = []
        recursive.append(recursive)

        with self.assertRaises(CanonicalJsonError):
            canonical_json_bytes(recursive)  # type: ignore[arg-type]


class DigestTest(unittest.TestCase):
    def test_canonical_json_has_a_typed_sha256_identity(self) -> None:
        value = {
            "z": [3, {"β": "雪"}],
            "a": {"t": True, "n": None},
        }

        self.assertEqual(
            canonical_sha256(value),
            Sha256Digest.parse(
                "sha256:"
                "1593dd0e82e2dec32138a0bc3b3b0ae45dc818c85f0ac4463b2662707f3dc16b"
            ),
        )

    def test_invalid_sha256_representations_cannot_create_a_digest(self) -> None:
        invalid_text = (
            None,
            "1593dd0e82e2dec32138a0bc3b3b0ae45dc818c85f0ac4463b2662707f3dc16b",
            "sha256:" + ("0" * 63),
            "sha256:" + ("0" * 65),
            "sha256:" + ("A" * 64),
            "sha256:" + ("g" * 64),
        )

        for value in invalid_text:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    Sha256Digest.parse(value)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            Sha256Digest("not-hex")


class TypedIdentityTest(unittest.TestCase):
    def test_persisted_identifiers_have_canonical_text_representations(self) -> None:
        version = SemanticVersion.parse("0.1.0-alpha.1+local.7")
        operation_id = OperationId.parse(
            "op_sha256:"
            "1593dd0e82e2dec32138a0bc3b3b0ae45dc818c85f0ac4463b2662707f3dc16b"
        )
        reason = ReasonCode.parse("provider_not_certified")

        self.assertEqual(str(version), "0.1.0-alpha.1+local.7")
        self.assertEqual(
            str(operation_id),
            "op_sha256:"
            "1593dd0e82e2dec32138a0bc3b3b0ae45dc818c85f0ac4463b2662707f3dc16b",
        )
        self.assertEqual(str(reason), "provider_not_certified")
        self.assertEqual(
            {member.value for member in ExitCode},
            {0, 2, 3, 4, 10, 20, 21, 22, 23, 24, 70},
        )

    def test_invalid_persisted_identifiers_are_rejected(self) -> None:
        invalid_versions = (
            "1.0",
            "01.0.0",
            "1.0.0-alpha..1",
            "1.0.0-alpha.01",
            "1.0.0+",
        )
        invalid_operations = (
            "sha256:" + ("0" * 64),
            "op_018f6b7c-2d91-7a30-8f4b-6e2d4c1a9b70",
            "op_sha256:" + ("0" * 63),
            "op_sha256:" + ("A" * 64),
        )
        invalid_reasons = (
            "Provider_not_certified",
            "provider-not-certified",
            "2_provider",
            "provider__missing",
            "provider_",
        )

        for value in invalid_versions:
            with self.subTest(kind="version", value=value):
                with self.assertRaises(ValueError):
                    SemanticVersion.parse(value)
        for value in invalid_operations:
            with self.subTest(kind="operation", value=value):
                with self.assertRaises(ValueError):
                    OperationId.parse(value)
        for value in invalid_reasons:
            with self.subTest(kind="reason", value=value):
                with self.assertRaises(ValueError):
                    ReasonCode.parse(value)

        with self.assertRaises(ValueError):
            SemanticVersion("not-a-version")
        with self.assertRaises(ValueError):
            OperationId("not-an-operation")
        with self.assertRaises(ValueError):
            ReasonCode("not-a-reason")


if __name__ == "__main__":
    unittest.main()
