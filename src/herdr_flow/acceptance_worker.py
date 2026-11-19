from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import sys
import unittest


class _StructuredResult(unittest.TextTestResult):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.passed: list[str] = []

    def addSuccess(self, test: unittest.case.TestCase) -> None:
        super().addSuccess(test)
        self.passed.append(test.id())


def _identifiers(items: list[object]) -> list[str]:
    result: list[str] = []
    for item in items:
        test = item[0] if isinstance(item, tuple) else item
        identifier = test.id() if hasattr(test, "id") else str(test)
        result.append(identifier)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="herdr-flow-acceptance-worker")
    parser.add_argument("--tier", required=True)
    parser.add_argument("--selectors", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        selectors = json.loads(arguments.selectors.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        parser.error(f"invalid selector file: {error}")
    if not isinstance(selectors, list) or any(
        not isinstance(selector, str) or not selector for selector in selectors
    ):
        parser.error("selector file must contain a non-empty string array")

    suite = unittest.TestSuite()
    invalid_selectors: list[str] = []
    for selector in selectors:
        loader = unittest.TestLoader()
        loaded = loader.loadTestsFromName(selector)
        if loader.errors or loaded.countTestCases() < 1:
            invalid_selectors.append(selector)
            continue
        suite.addTests(loaded)
    if invalid_selectors:
        payload = {
            "schema": "herdr-flow.acceptance-worker-result@1",
            "tier": arguments.tier,
            "attempts": 1,
            "passed": [],
            "failures": [],
            "errors": [
                f"selector_load_failed:{selector}"
                for selector in invalid_selectors
            ],
            "skipped": [],
            "expected_failures": [],
            "unexpected_successes": [],
        }
        print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        return 1

    stream = io.StringIO()
    runner = unittest.TextTestRunner(
        stream=stream,
        verbosity=0,
        buffer=True,
        resultclass=_StructuredResult,
    )
    result = runner.run(suite)
    payload = {
        "schema": "herdr-flow.acceptance-worker-result@1",
        "tier": arguments.tier,
        "attempts": 1,
        "passed": result.passed,
        "failures": _identifiers(result.failures),
        "errors": _identifiers(result.errors),
        "skipped": _identifiers(result.skipped),
        "expected_failures": _identifiers(result.expectedFailures),
        "unexpected_successes": _identifiers(result.unexpectedSuccesses),
    }
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
