import json
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from agent_model_transport import Backend, Rpc, RpcError, local_thread


class ModelTransportTest(unittest.TestCase):
    def test_rpc_ignores_notifications_and_closes_only_its_proxy(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "proxy.py"
            script.write_text('''import sys,json
for line in sys.stdin:
    item=json.loads(line)
    if "id" not in item: continue
    print(json.dumps({"method":"notice","params":{}}),flush=True)
    print(json.dumps({"id":item["id"],"result":{"method":item["method"],"params":item["params"]}}),flush=True)
''')
            with Rpc([sys.executable, str(script)], ("initialize", {"clientInfo": {}})) as rpc:
                result = rpc.call("thread/settings/update", {"threadId": "thread1", "model": "GLM-5.4"})
                self.assertEqual(result["params"], {"threadId": "thread1", "model": "GLM-5.4"})
            self.assertIsNotNone(rpc.process.poll())

    def test_rpc_error_does_not_echo_server_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "proxy.py"
            script.write_text('''import sys,json
item=json.loads(sys.stdin.readline())
print(json.dumps({"id":item["id"],"error":{"code":-1,"message":"secret-token"}}),flush=True)
''')
            with self.assertRaises(RpcError) as raised:
                Rpc([sys.executable, str(script)], ("initialize", {}))
            self.assertNotIn("secret-token", str(raised.exception))

    def test_empty_cli_directory_uses_existing_daemon_and_paginates(self):
        class NativeDirectory:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def call(self, method, params):
                self.method = method
                if "cursor" not in params:
                    return {"data": [{"id": "GLM-5.4", "modelProviderId": "trae"}], "nextCursor": "next"}
                return {"data": [{"id": "Other", "modelProviderId": "custom"},
                                 {"id": "Hidden", "hidden": True}, {"model": "DeepSeek-V4-Pro"}]}
        result = subprocess.CompletedProcess([], 0, stdout="[]")
        directory = NativeDirectory()
        with mock.patch("agent_model_transport.subprocess.run", return_value=result), \
             mock.patch.object(Backend, "trae", return_value=directory):
            self.assertEqual(Backend().catalog(), {"GLM-5.4", "DeepSeek-V4-Pro"})
            self.assertEqual(directory.method, "model/list")

    def test_foreground_session_argument_proves_exact_thread(self):
        expected = "01a21592-f4c3-7bc2-92c3-f717121e665b"
        terminal = {"foreground": {"argv": ["traex", "--session-id", expected]}}
        self.assertEqual(local_thread(terminal), expected)

    def test_resume_subcommand_proves_thread_without_process_scan(self):
        expected = "01a21592-f4c3-7bc2-92c3-f717121e665b"
        for command in ("traex", "/usr/local/bin/traecli"):
            with self.subTest(command=command), mock.patch("agent_model_transport.subprocess.run") as process:
                self.assertEqual(local_thread({"foreground": {"argv": [command, "resume", expected]}}), expected)
                process.assert_not_called()

    def test_legacy_thread_join_is_unique_and_ignores_stale_environment_hint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sessions = root / "cli/sessions/2026/11/26"
            sessions.mkdir(parents=True)
            stamp = "2026-11-26T01:00:00Z"
            created = int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()*1000)
            terminal = {"address": "t1", "created_ms": created, "cwd": "/workspace",
                        "foreground": {"pid": 123, "cwd": "/workspace", "argv": ["traex"]}}
            def save(name, thread):
                (sessions / name).write_text(json.dumps({"type": "session_meta", "payload":
                    {"id": thread, "timestamp": stamp, "cwd": "/workspace"}})+'\n')
            save("first.jsonl", "correct-thread")
            process = subprocess.CompletedProcess([], 0, stdout="HC_TERMINAL_ID=t1 TRAECLI_THREAD_ID=stale")
            with mock.patch.dict("os.environ", {"TRAE_HOME": str(root)}), \
                 mock.patch("agent_model_transport.subprocess.run", return_value=process), \
                 mock.patch.object(Path, "read_bytes", side_effect=FileNotFoundError):
                self.assertEqual(local_thread(terminal), "correct-thread")
                save("second.jsonl", "ambiguous-thread")
                self.assertIsNone(local_thread(terminal))


if __name__ == "__main__":
    unittest.main()
