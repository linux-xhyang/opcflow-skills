from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from herdr_flow.provider_tools import (
    ProviderToolError,
    ProviderToolPolicy,
    ProviderToolServer,
)


class ProviderToolPolicyTest(unittest.TestCase):
    @staticmethod
    def _git_metadata_snapshot(repository: Path) -> tuple[tuple[object, ...], ...]:
        records: list[tuple[object, ...]] = []
        metadata = repository / ".git"
        for path in sorted(metadata.rglob("*")):
            relative = str(path.relative_to(metadata))
            stat_result = path.lstat()
            payload = path.read_bytes() if path.is_file() else b""
            records.append(
                (
                    relative,
                    stat_result.st_mode,
                    stat_result.st_mtime_ns,
                    payload,
                )
            )
        return tuple(records)

    def test_read_tools_are_role_scoped_and_reject_escape_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "source"
            source.mkdir()
            fixture = source / "fixture.txt"
            fixture.write_text("fixture-v1\nsecond\n", encoding="utf-8")
            outside = root / "outside.txt"
            outside.write_text("outside\n", encoding="utf-8")
            linked = source / "linked.txt"
            linked.symlink_to(outside)
            policy = ProviderToolPolicy.from_environment(
                {
                    "HERDR_FLOW_ROLE": "analyzer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps([str(source)]),
                }
            )

            names = tuple(item["name"] for item in policy.tool_definitions())
            self.assertEqual(
                names, ("read_source", "list_source", "search_source")
            )
            self.assertEqual(
                policy.call("read_source", {"path": str(fixture)}),
                "1:fixture-v1\n2:second",
            )
            self.assertEqual(
                policy.call(
                    "search_source",
                    {"root": str(source), "query": "fixture-v1"},
                ),
                "fixture.txt:1:fixture-v1",
            )
            self.assertEqual(
                policy.call(
                    "list_source", {"root": str(source), "pattern": "*.txt"}
                ),
                "fixture.txt",
            )
            for path in (outside, linked):
                with self.subTest(path=path):
                    with self.assertRaises(ProviderToolError):
                        policy.call("read_source", {"path": str(path)})
            with self.assertRaises(ProviderToolError):
                policy.call(
                    "inspect_git",
                    {"repository": str(source), "operation": "head"},
                )

    def test_read_source_fails_closed_when_parent_is_swapped_during_open(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "source"
            parent = source / "parent"
            parent.mkdir(parents=True)
            fixture = parent / "fixture.txt"
            fixture.write_text("approved\n", encoding="utf-8")
            outside = root / "outside"
            outside.mkdir()
            (outside / "fixture.txt").write_text("outside-secret\n", encoding="utf-8")
            policy = ProviderToolPolicy.from_environment(
                {
                    "HERDR_FLOW_ROLE": "analyzer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps([str(source)]),
                }
            )
            original_open = os.open
            swapped = False

            def racing_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
                nonlocal swapped
                if not swapped and (path == fixture or path == "parent"):
                    swapped = True
                    parent.rename(source / "parent-original")
                    parent.symlink_to(outside, target_is_directory=True)
                return original_open(path, flags, *args, **kwargs)

            with mock.patch("herdr_flow.provider_tools.os.open", side_effect=racing_open):
                with self.assertRaises(ProviderToolError):
                    policy.call("read_source", {"path": str(fixture)})
            self.assertTrue(swapped)

    def test_policy_rejects_replaced_source_root_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "source"
            source.mkdir()
            (source / "fixture.txt").write_text("approved\n", encoding="utf-8")
            policy = ProviderToolPolicy.from_environment(
                {
                    "HERDR_FLOW_ROLE": "analyzer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps([str(source)]),
                }
            )

            source.rename(root / "source-original")
            source.mkdir()
            (source / "fixture.txt").write_text("replacement\n", encoding="utf-8")

            with self.assertRaises(ProviderToolError):
                policy.call("read_source", {"path": str(source / "fixture.txt")})

    def test_committer_exposes_only_bounded_read_only_git_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory).resolve() / "repository"
            repository.mkdir()
            environment = {
                "HOME": str(repository.parent / "home"),
                "LANG": "C",
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            }
            subprocess.run(
                ("git", "init", "-q"), cwd=repository, env=environment, check=True
            )
            subprocess.run(
                ("git", "config", "user.name", "Fixture"),
                cwd=repository,
                env=environment,
                check=True,
            )
            subprocess.run(
                ("git", "config", "user.email", "fixture@example.invalid"),
                cwd=repository,
                env=environment,
                check=True,
            )
            (repository / "owned.txt").write_text("baseline\n", encoding="utf-8")
            subprocess.run(
                ("git", "add", "--", "owned.txt"),
                cwd=repository,
                env=environment,
                check=True,
            )
            subprocess.run(
                ("git", "commit", "-q", "-m", "baseline"),
                cwd=repository,
                env=environment,
                check=True,
            )
            head = subprocess.run(
                ("git", "rev-parse", "HEAD"),
                cwd=repository,
                env=environment,
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.strip()
            (repository / "owned.txt").write_text("candidate\n", encoding="utf-8")
            policy = ProviderToolPolicy.from_environment(
                {
                    "HERDR_FLOW_ROLE": "committer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps([str(repository)]),
                }
            )

            self.assertEqual(
                tuple(item["name"] for item in policy.tool_definitions()),
                ("inspect_git",),
            )
            self.assertEqual(
                policy.call(
                    "inspect_git",
                    {"repository": str(repository), "operation": "head"},
                ).strip(),
                head,
            )
            self.assertIn(
                " M owned.txt",
                policy.call(
                    "inspect_git",
                    {"repository": str(repository), "operation": "status"},
                ),
            )
            with self.assertRaises(ProviderToolError):
                policy.call(
                    "inspect_git",
                    {"repository": str(repository), "operation": "commit"},
                )
            with self.assertRaises(ProviderToolError):
                policy.call("read_source", {"path": str(repository / "owned.txt")})

    def test_git_inspection_never_executes_repository_configured_programs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            repository = root / "repository"
            repository.mkdir()
            environment = {
                "HOME": str(root / "home"),
                "LANG": "C",
                "PATH": "/usr/bin:/bin",
            }
            subprocess.run(
                ("git", "init", "-q"), cwd=repository, env=environment, check=True
            )
            subprocess.run(
                ("git", "config", "user.name", "Fixture"),
                cwd=repository,
                env=environment,
                check=True,
            )
            subprocess.run(
                ("git", "config", "user.email", "fixture@example.invalid"),
                cwd=repository,
                env=environment,
                check=True,
            )
            (repository / ".gitattributes").write_text(
                "*.txt filter=hostile diff=hostile\n", encoding="utf-8"
            )
            (repository / "owned.txt").write_text("baseline\n", encoding="utf-8")
            subprocess.run(
                ("git", "add", "--", ".gitattributes", "owned.txt"),
                cwd=repository,
                env=environment,
                check=True,
            )
            subprocess.run(
                ("git", "commit", "-q", "-m", "baseline"),
                cwd=repository,
                env=environment,
                check=True,
            )
            executed = root / "external-program-executed"
            hostile = f"touch {executed} && cat"
            for key in (
                "filter.hostile.clean",
                "diff.hostile.command",
                "core.fsmonitor",
                "core.pager",
            ):
                subprocess.run(
                    ("git", "config", key, hostile),
                    cwd=repository,
                    env=environment,
                    check=True,
                )
            (repository / "owned.txt").write_text("candidate\n", encoding="utf-8")
            policy = ProviderToolPolicy.from_environment(
                {
                    "HERDR_FLOW_ROLE": "committer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps([str(repository)]),
                }
            )
            before = self._git_metadata_snapshot(repository)
            outputs: dict[str, str] = {}

            for operation in ("head", "status", "diff", "diff_cached"):
                with self.subTest(operation=operation):
                    outputs[operation] = policy.call(
                        "inspect_git",
                        {"repository": str(repository), "operation": operation},
                    )

            self.assertIn(" M owned.txt", outputs["status"])
            self.assertIn("-baseline", outputs["diff"])
            self.assertIn("+candidate", outputs["diff"])
            self.assertEqual(outputs["diff_cached"], "")
            self.assertFalse(executed.exists())
            self.assertEqual(self._git_metadata_snapshot(repository), before)

    def test_mcp_server_returns_tools_and_sanitized_call_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve()
            fixture = source / "fixture.txt"
            fixture.write_text("fixture-v1\n", encoding="utf-8")
            server = ProviderToolServer(
                ProviderToolPolicy(role="analyzer", source_roots=(source,))
            )

            listed = server.handle(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            )
            self.assertEqual(
                [item["name"] for item in listed["result"]["tools"]],
                ["read_source", "list_source", "search_source"],
            )
            read = server.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "read_source",
                        "arguments": {"path": str(fixture)},
                    },
                }
            )
            self.assertFalse(read["result"]["isError"])
            self.assertEqual(
                read["result"]["content"][0]["text"], "1:fixture-v1"
            )
            denied = server.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "read_source",
                        "arguments": {"path": "/etc/passwd"},
                    },
                }
            )
            self.assertTrue(denied["result"]["isError"])
            self.assertNotIn("/etc/passwd", json.dumps(denied))

    def test_stdio_server_conformance_is_fast_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve()
            fixture = source / "fixture.txt"
            fixture.write_text("fixture-v1\n", encoding="utf-8")
            requests = (
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "read_source",
                        "arguments": {"path": str(fixture)},
                    },
                },
            )
            completed = subprocess.run(
                (sys.executable, "-m", "herdr_flow.provider_tools"),
                env={
                    **os.environ,
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    "HERDR_FLOW_ROLE": "analyzer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps([str(source)]),
                },
                input="".join(json.dumps(item) + "\n" for item in requests),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                timeout=5,
            )

            responses = [json.loads(line) for line in completed.stdout.splitlines()]
            self.assertEqual([item["id"] for item in responses], [1, 2, 3])
            self.assertEqual(
                responses[-1]["result"]["content"][0]["text"], "1:fixture-v1"
            )
            self.assertEqual(completed.stderr, "")


if __name__ == "__main__":
    unittest.main()
