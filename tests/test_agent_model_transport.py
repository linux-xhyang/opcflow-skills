import json
import copy
import base64
import hashlib
import socket
import struct
import threading
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from agent_model_transport import Backend, Rpc, RpcError, UnixWebSocketRpc, local_thread


class FakeControlSocket:
    def __init__(self, directory, mode="normal"):
        self.path = Path(directory) / "control.sock"
        self.mode = mode
        self.messages = []
        self.errors = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.path))
        self.server.listen(1)
        self.server.settimeout(2)
        self.thread = threading.Thread(target=self.serve)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.thread.join(2)
        self.server.close()
        if self.errors:
            raise self.errors[0]

    def serve(self):
        try:
            with self.server.accept()[0] as connection:
                connection.settimeout(2)
                data = b""
                while b"\r\n\r\n" not in data:
                    data += connection.recv(4096)
                key = next(line.split(b":",1)[1].strip() for line in data.split(b"\r\n")
                           if line.lower().startswith(b"sec-websocket-key:"))
                accept = base64.b64encode(hashlib.sha1(key+b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
                if self.mode == "slow_stages":
                    time.sleep(.04)
                if self.mode == "bad_upgrade":
                    accept = b"wrong"
                connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: "+accept+b"\r\n\r\n")
                if self.mode == "bad_upgrade":
                    return
                def exact(n):
                    result=b""
                    while len(result)<n:
                        chunk=connection.recv(n-len(result))
                        if not chunk:raise EOFError()
                        result+=chunk
                    return result
                def receive():
                    first,second=exact(2)
                    if not second & 128:
                        raise AssertionError("client frame must be masked")
                    length=second&127
                    if length==126:length=struct.unpack("!H",exact(2))[0]
                    if length==127:length=struct.unpack("!Q",exact(8))[0]
                    mask=exact(4);raw=exact(length)
                    return first&15,bytes(c^mask[i%4] for i,c in enumerate(raw))
                def send(raw,opcode=1,final=True):
                    length=len(raw)
                    head=bytes([(128 if final else 0)|opcode,length]) if length<126 else bytes([(128 if final else 0)|opcode,126])+struct.pack("!H",length)
                    connection.sendall(head+raw)
                _,raw=receive();initialize=json.loads(raw);self.messages.append(initialize)
                if self.mode=="timeout":
                    connection.recv(1)  # Wait for the bounded client's close.
                    return
                if self.mode=="error":
                    send(json.dumps({"id":initialize['id'],"error":{"code":-123,"message":"private-key-value"}}).encode())
                    return
                if self.mode == "slow_stages":
                    time.sleep(.04)
                send(json.dumps({"id":initialize['id'],"result":{}}).encode())
                _,raw=receive();self.messages.append(json.loads(raw))
                _,raw=receive();query=json.loads(raw);self.messages.append(query)
                response=json.dumps({"id":query['id'],"result":{"thread":{"id":"native-thread","model":"GPT-6.2-Sol","modelProvider":"trae","status":{"type":"idle"}}}}).encode()
                if self.mode=="fragment":
                    send(b"ping",opcode=9)
                    send(response[:25],final=False)
                    send(response[25:],opcode=0)
                    opcode,pong=receive()
                    if (opcode,pong)!=(10,b"ping"):raise AssertionError("missing WebSocket pong")
                else:
                    send(response)
        except (EOFError, socket.timeout, BrokenPipeError):
            pass
        except Exception as error:
            self.errors.append(error)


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

    def test_rpc_pipe_write_and_proxy_close_share_the_absolute_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "blocked-proxy.py"
            script.write_text("import time\ntime.sleep(10)\n")
            started = time.monotonic()
            with self.assertRaisesRegex(RpcError, "timeout"):
                Rpc([sys.executable, str(script)],
                    ("initialize", {"payload": "x" * 2_000_000}), timeout=.05)
            self.assertLess(time.monotonic() - started, .2)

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

    def test_session_title_argument_does_not_prove_native_thread(self):
        expected = "01a21592-f4c3-7bc2-92c3-f717121e665b"
        terminal = {"foreground": {"argv": ["traex", "--session-id", expected]}}
        self.assertIsNone(local_thread(terminal))

    def test_foreign_foreground_cannot_claim_a_loaded_resume_thread(self):
        expected = "01a21592-f4c3-7bc2-92c3-f717121e665b"
        self.assertIsNone(local_thread({"foreground": {"argv": ["bash", "--resume", expected]}}))

    def test_resume_subcommand_proves_thread_without_process_scan(self):
        expected = "01a21592-f4c3-7bc2-92c3-f717121e665b"
        for command in ("traex", "/usr/local/bin/traecli"):
            with self.subTest(command=command), mock.patch("agent_model_transport.subprocess.run") as process:
                self.assertEqual(local_thread({"foreground": {"argv": [command, "resume", expected]}}), expected)
                process.assert_not_called()

    def test_same_cwd_session_files_are_not_binding_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sessions = root / "cli/sessions/2026/11/26"
            sessions.mkdir(parents=True)
            stamp = "2026-11-26T01:00:00Z"
            terminal = {"address": "t1", "created_ms": 1, "cwd": "/workspace",
                        "foreground": {"pid": 123, "cwd": "/workspace", "argv": ["traex"]}}
            def save(name, thread):
                (sessions / name).write_text(json.dumps({"type": "session_meta", "payload":
                    {"id": thread, "timestamp": stamp, "cwd": "/workspace"}})+'\n')
            save("first.jsonl", "01a21592-f4c3-7bc2-92c3-f717121e665b")
            process = subprocess.CompletedProcess([], 0, stdout="HC_TERMINAL_ID=t1 TRAECLI_THREAD_ID=stale")
            with mock.patch.dict("os.environ", {"TRAE_HOME": str(root)}), \
                 mock.patch("agent_model_transport.subprocess.run", return_value=process), \
                 mock.patch.object(Path, "read_bytes", side_effect=FileNotFoundError):
                self.assertIsNone(local_thread(terminal))

    def test_inbox_cannot_activate_an_unregistered_launch_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            sessions=root/'sessions/2026/11/27'
            sessions.mkdir(parents=True)
            stamp='2026-11-27T09:50:00Z'
            native='01a21c69-697f-7de2-87f3-b91cd3cb013c'
            session = sessions/'native.jsonl'
            session.write_text(json.dumps({'type':'session_meta','payload':{'id':native,'timestamp':stamp,'cwd':'/workspace'}})+'\n')
            inbox=str(session)+'.artifacts/inbox'
            terminal={'address':'t54','created_ms':1,'foreground':{'pid':123,'cwd':'/workspace','argv':['traex','--session-id','7b82ff3c-b589-4658-b9f4-6258d6d8ccb5']}}
            process=subprocess.CompletedProcess([],0,stdout=f'HC_TERMINAL_ID=t54 TRAECLI_THREAD_ID=stale TRAECLI_SESSION_INBOX={inbox}')
            with mock.patch('agent_model_transport.subprocess.run',return_value=process),mock.patch.object(Path,'read_bytes',side_effect=FileNotFoundError):
                self.assertIsNone(local_thread(terminal))

    def test_newest_turn_accepts_cursor_to_older_history_without_following_it(self):
        class NativeTurn:
            def __init__(self): self.calls = []
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def call(self, method, params):
                self.calls.append((method, params))
                return {'data': [{'id': 'newest', 'status': 'completed',
                    'itemsView': 'full' if params['itemsView'] == 'full' else 'summary', 'items': [
                    {'type': 'userMessage', 'id': 'user-1',
                     'content': [{'type': 'text', 'text': 'frozen task'}]}]}],
                        'nextCursor': 'opaque-older-turn-cursor'}
        for full in (False, True):
            with self.subTest(full=full):
                rpc = NativeTurn()
                with mock.patch.object(Backend, 'trae', return_value=rpc):
                    result = (Backend().latest_turn_full('owned-thread') if full
                              else Backend().latest_turn('owned-thread'))
                self.assertEqual(result['id'], 'newest')
                self.assertEqual(result['status'], 'completed')
                if full: self.assertEqual(result['user_input'], 'frozen task')
                self.assertEqual(len(rpc.calls), 1)
                self.assertEqual(rpc.calls[0][1]['limit'], 1)
                self.assertNotIn('cursor', rpc.calls[0][1])

    def test_registered_launch_nonce_requires_complete_instance_and_native_proof(self):
        token = '614761e1-e222-41e4-8bb9-a5595dd04ac8'
        native = '01a21c7b-f00c-77e1-a693-61b8c25f335a'
        terminal = {'address': 't55', 'parent': 't3d', 'state': 'live', 'pid': 123,
                    'created_ms': 1795774212669, 'title': token + ' | workspace',
                    'labels': {'role': 'developer', 'pool': 'pool'},
                    'foreground': {'pid': 123, 'cwd': '/workspace',
                                   'argv': ['traex', '--session-id', token]}}
        row = {'id': native, 'name': token, 'cwd': '/workspace', 'source': 'cli',
               'modelProvider': 'trae', 'createdAt': 1795774212}
        backend = Backend()

        class Directory:
            def __init__(self, result): self.result = result
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def call(self, method, params):
                self.method, self.params = method, params
                return self.result

        def prove(result=None, actual_terminal=None, owner='t55', expected=native, launch_token=token,
                  replacements=None):
            directory = Directory(result if result is not None else {'data': [row], 'nextCursor': None})
            current = actual_terminal or terminal
            process = subprocess.CompletedProcess([], 0, stdout='HC_TERMINAL_ID=' + owner)
            with mock.patch.object(backend, 'get_terminal', side_effect=replacements or [current, current]), \
                 mock.patch.object(backend, 'trae', return_value=directory) as transport, \
                 mock.patch.object(Path, 'read_bytes', side_effect=FileNotFoundError), \
                 mock.patch('agent_model_transport.subprocess.run', return_value=process):
                value = backend.launch_thread_identity(current, launch_token, expected=expected)
            return value, directory, transport

        value, directory, _ = prove()
        self.assertEqual(value, native)
        self.assertEqual(directory.method, 'thread/list')
        self.assertTrue(directory.params['useStateDbOnly'])
        self.assertEqual(directory.params['searchTerm'], token)
        for field, value in [('name', 'arbitrary title'), ('cwd', '/other'), ('source', 'vscode'),
                             ('modelProvider', 'foreign'), ('createdAt', 1), ('id', 'invalid')]:
            with self.subTest(native_field=field):
                wrong = dict(row, **{field: value})
                self.assertIsNone(prove({'data': [wrong], 'nextCursor': None})[0])
        for result in ({'data': [row, row], 'nextCursor': None},
                       {'data': [row], 'nextCursor': 'more'}, {'data': [], 'nextCursor': None}):
            with self.subTest(result=result): self.assertIsNone(prove(result)[0])
        for field, value in [('title', 'other | workspace'), ('pid', 999), ('state', 'finished')]:
            with self.subTest(terminal_field=field):
                wrong = dict(terminal, **{field: value})
                self.assertIsNone(prove(actual_terminal=wrong)[0])
        self.assertIsNone(prove(owner='foreign')[0])
        self.assertIsNone(prove(launch_token=None)[0])
        self.assertIsNone(prove(expected='another-native-thread')[0])
        changed = copy.deepcopy(terminal)
        changed['foreground']['pid'] = changed['pid'] = 999
        self.assertIsNone(prove(replacements=[terminal, changed])[0])

    def test_process_bound_inbox_rejects_terminal_or_cwd_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            session=Path(directory)/'native.jsonl'
            native='01a21c69-697f-7de2-87f3-b91cd3cb013c'
            session.write_text(json.dumps({'type':'session_meta','payload':{'id':native,'cwd':'/other'}})+'\n')
            terminal={'address':'t54','foreground':{'pid':123,'cwd':'/workspace','argv':['traex']}}
            inbox=str(session)+'.artifacts/inbox'
            for terminal_id in ('other','t54'):
                process=subprocess.CompletedProcess([],0,stdout=f'HC_TERMINAL_ID={terminal_id} TRAECLI_SESSION_INBOX={inbox}')
                with mock.patch('agent_model_transport.subprocess.run',return_value=process),mock.patch.object(Path,'read_bytes',side_effect=FileNotFoundError):
                    self.assertIsNone(local_thread(terminal))

    def test_matching_inherited_thread_and_inbox_are_rejected_at_both_identity_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            native = '01a21c69-697f-7de2-87f3-b91cd3cb013c'
            stamp = '2026-11-27T09:50:00Z'
            created = int(datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp() * 1000)
            session = Path(directory) / 'native.jsonl'
            session.write_text(json.dumps({'type': 'session_meta', 'payload': {
                'id': native, 'cwd': '/workspace', 'timestamp': stamp}}) + '\n')
            inbox = str(session) + '.artifacts/inbox'
            terminal = {'address': 't54', 'state': 'live', 'pid': 123,
                        'created_ms': created, 'foreground': {
                            'pid': 123, 'cwd': '/workspace', 'argv': ['traex']}}
            inherited = (f'HC_TERMINAL_ID=t54\0TRAECLI_THREAD_ID={native}\0'
                         f'TRAECLI_SESSION_INBOX={inbox}\0').encode()
            backend = Backend()
            with mock.patch.object(Path, 'read_bytes', return_value=inherited), \
                 mock.patch.object(backend, 'get_terminal',
                                   return_value=copy.deepcopy(terminal)):
                self.assertIsNone(local_thread(terminal))
                self.assertIsNone(backend.thread_identity(terminal))

    def test_websocket_control_reads_loaded_model_and_masks_client_frames(self):
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='opc-ws-') as directory,FakeControlSocket(directory) as server:
            with UnixWebSocketRpc(server.path,timeout=1) as rpc:
                result=rpc.call('thread/read',{'threadId':'native-thread','includeTurns':False})
                self.assertEqual(result['thread']['model'],'GPT-6.2-Sol')
            self.assertEqual([item['method'] for item in server.messages],['initialize','initialized','thread/read'])
            self.assertTrue(server.path.exists())

    def test_websocket_fragment_and_ping_are_supported(self):
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='opc-ws-') as directory,FakeControlSocket(directory,'fragment') as server:
            with UnixWebSocketRpc(server.path,timeout=1) as rpc:
                self.assertEqual(rpc.call('thread/read',{})['thread']['id'],'native-thread')

    def test_websocket_upgrade_is_validated_before_any_rpc(self):
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='opc-ws-') as directory,FakeControlSocket(directory,'bad_upgrade') as server:
            with self.assertRaisesRegex(RpcError,'upgrade'):
                UnixWebSocketRpc(server.path,timeout=1)
            self.assertEqual(server.messages,[])

    def test_websocket_error_does_not_expose_server_secrets(self):
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='opc-ws-') as directory,FakeControlSocket(directory,'error') as server:
            with self.assertRaises(RpcError) as caught:
                UnixWebSocketRpc(server.path,timeout=1)
            self.assertIn('-123',str(caught.exception))
            self.assertNotIn('private-key-value',str(caught.exception))

    def test_websocket_timeout_is_bounded_without_starting_proxy(self):
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='opc-ws-') as directory,FakeControlSocket(directory,'timeout') as server:
            with mock.patch('agent_model_transport.subprocess.Popen') as process:
                with self.assertRaisesRegex(RpcError,'timeout'):
                    UnixWebSocketRpc(server.path,timeout=.05)
                process.assert_not_called()

    def test_websocket_multistage_work_shares_one_real_elapsed_deadline(self):
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="opc-ws-") as directory, \
             FakeControlSocket(directory, "slow_stages") as server:
            started = time.monotonic()
            with self.assertRaisesRegex(RpcError, "timeout"):
                UnixWebSocketRpc(server.path, timeout=.06)
            self.assertLess(time.monotonic() - started, .14)

    def test_latest_turn_uses_one_bounded_summary_query(self):
        rpc = mock.MagicMock()
        rpc.__enter__.return_value = rpc
        rpc.call.return_value = {"data": [{"id": "turn-7", "status": "completed",
                                           "ignored": "not exposed"}], "nextCursor": None}
        with mock.patch.object(Backend, "trae", return_value=rpc):
            self.assertEqual(Backend().latest_turn("native-thread"),
                             {"id": "turn-7", "status": "completed"})
        rpc.call.assert_called_once_with("thread/turns/list", {
            "threadId": "native-thread", "limit": 1, "sortDirection": "desc",
            "itemsView": "summary"})

    def test_latest_turn_preserves_empty_and_rejects_malformed_or_future_status(self):
        for payload, expected in (({"data": [], "nextCursor": None}, None),
                                  ({"data": {}, "nextCursor": None}, RpcError),
                                  ({"data": [{"id": "x", "status": "future"}], "nextCursor": None}, RpcError),
                                  ({"data": [{"id": "x", "status": "completed"},
                                             {"id": "y", "status": "completed"}],
                                    "nextCursor": None}, RpcError),
                                  ({"data": []}, RpcError)):
            rpc = mock.MagicMock()
            rpc.__enter__.return_value = rpc
            rpc.call.return_value = payload
            with mock.patch.object(Backend, "trae", return_value=rpc):
                if expected is None:
                    self.assertIsNone(Backend().latest_turn("native-thread"))
                else:
                    with self.assertRaises(expected):
                        Backend().latest_turn("native-thread")

    def test_latest_full_turn_returns_only_single_user_input(self):
        rpc = mock.MagicMock()
        rpc.__enter__.return_value = rpc
        rpc.call.return_value = {"data": [{"id": "turn", "status": "completed", "itemsView": "full", "items": [
            {"type": "userMessage", "id": "user-1",
             "content": [{"type": "text", "text": "frozen"}]}]}],
            "nextCursor": None}
        with mock.patch.object(Backend, "trae", return_value=rpc):
            self.assertEqual(Backend().latest_turn_full("thread"),
                             {"id": "turn", "status": "completed", "user_input": "frozen"})
        rpc.call.assert_called_once_with("thread/turns/list", {
            "threadId": "thread", "limit": 1, "sortDirection": "desc", "itemsView": "full"})
        rpc.call.return_value["data"][0]["status"] = []
        with mock.patch.object(Backend, "trae", return_value=rpc):
            with self.assertRaises(RpcError):
                Backend().latest_turn_full("thread")

    def test_latest_full_turn_rejects_summary_and_any_malformed_item_envelope(self):
        valid = {"data": [{"id": "turn", "status": "completed", "itemsView": "full", "items": [
            {"type": "userMessage", "id": "user-1",
             "content": [{"type": "text", "text": "frozen"}]},
            {"type": "agentMessage", "id": "agent-1"}]}],
                 "nextCursor": "typed-history-cursor"}
        for mutate in (
                lambda value: value["data"][0].update(itemsView="summary"),
                lambda value: (value["data"][0].pop("itemsView"), value.update(itemsView="full")),
                lambda value: value["data"][0]["items"].append({"content": []}),
                lambda value: value["data"][0]["items"].append("malformed"),
                lambda value: value["data"][0]["items"][0].pop("id"),
                lambda value: value["data"][0]["items"][0].update(id=""),
                lambda value: value["data"][0]["items"][0].update(id=1),
                lambda value: value["data"][0]["items"][1].pop("id"),
                lambda value: value["data"][0]["items"][1].update(type=[]),
                lambda value: value["data"][0]["items"][1].update(type={}),
                lambda value: value["data"][0]["items"][1].update(type=None),
                lambda value: value["data"][0]["items"][1].update(type=1),
                lambda value: value["data"][0]["items"][1].update(type=True),
                lambda value: value["data"][0]["items"][1].update(type="toolResult")):
            payload = copy.deepcopy(valid)
            mutate(payload)
            rpc = mock.MagicMock()
            rpc.__enter__.return_value = rpc
            rpc.call.return_value = payload
            with mock.patch.object(Backend, "trae", return_value=rpc):
                with self.assertRaises(RpcError):
                    Backend().latest_turn_full("thread")

    def test_latest_full_turn_accepts_every_generated_item_discriminator(self):
        types = [
            "functionCallOutput", "userMessage", "taskNotification", "hookPrompt",
            "agentMessage", "sessionPeerMessage", "plan", "reasoning",
            "commandExecution", "terminalInteraction", "fileChange", "mcpToolCall",
            "dynamicToolCall", "collabAgentToolCall", "subAgentActivity", "webSearch",
            "imageView", "imageGeneration", "enteredReviewMode", "exitedReviewMode",
            "worktreeSessionEntered", "worktreeSessionExited", "contextCompaction", "sleep",
        ]
        items = [{"type": item_type, "id": f"item-{index}"}
                 for index, item_type in enumerate(types)]
        user = next(item for item in items if item["type"] == "userMessage")
        user["content"] = [{"type": "text", "text": "frozen"}]
        rpc = mock.MagicMock()
        rpc.__enter__.return_value = rpc
        rpc.call.return_value = {"data": [{"id": "turn", "status": "completed",
                                            "itemsView": "full", "items": items}],
                                 "nextCursor": None}
        with mock.patch.object(Backend, "trae", return_value=rpc):
            self.assertEqual(Backend().latest_turn_full("thread")["user_input"], "frozen")


if __name__ == "__main__":
    unittest.main()
