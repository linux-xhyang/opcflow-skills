import assert from "node:assert/strict";
import test from "node:test";
import {createEmacsOpener} from "./editor.js";
import {createEmacsLinkHandler} from "./runtime.js";
import {parseRemoteLink, resolveRemotePath} from "./path-policy.js";

const targets = {"yun-pc": {method: "ssh", host: "yun-pc"}};
const click = (raw = "../src/代码.cpp:88:7") => ({
  link: {kind: "file", path: null, raw},
  source: {machine: "yun-pc", terminal: "yun-pc/t2k", cwd: "/work/build", space: "s1"},
});
function fixture(overrides = {}) {
  const checks = [], calls = [];
  const openFile = createEmacsOpener({targets,
    isFile: async (...args) => { checks.push(args); return true; },
    exec: async (...args) => {calls.push(args); return {code: 0};}, ...overrides});
  return {checks, calls, openFile, handler: createEmacsLinkHandler({openFile})};
}

test("remote link checks original machine and sends TRAMP path and coordinates to local client", async () => {
  const f = fixture();
  assert.equal(await f.handler(click()), "handled");
  assert.deepEqual(f.checks, [["/work/src/代码.cpp", "yun-pc"]]);
  assert.deepEqual(f.calls, [["emacsclient", ["--no-wait", "--timeout=3", "--alternate-editor=/usr/bin/false", "--", "+88:7", "/ssh:yun-pc:/work/src/代码.cpp"],
    {cwd: undefined, on: null, timeout: 25000}]]);
});
test("Files-style absolute paths use the same opener and keep shell characters in one argv", async () => {
  const f = fixture(), path = "/work/quote ' $() `x`.cpp";
  await f.openFile({machine: "yun-pc", path, cwd: "/remote/only"});
  assert.equal(f.calls[0][1].at(-1), `/ssh:yun-pc:${path}`);
  assert.equal(f.calls[0][2].cwd, undefined);
});
test("missing or malformed SSH mapping fails before file checks or client requests", async () => {
  const f = fixture();
  for (const machine of ["unknown", "toString", "__proto__"]) {
    await assert.rejects(f.openFile({machine, path: "/work/a.cpp"}), /TRAMP SSH 映射/);
  }
  const bad = fixture({targets: {"yun-pc": {method: "ssh", host: "evil|host:"}}});
  await assert.rejects(bad.handler(click()), /无效/);
  assert.equal(f.checks.length, 0); assert.equal(bad.checks.length, 0);
});
test("missing remote file fails without cwd guessing or editor fallback", async () => {
  let fallback = 0;
  const f = fixture({isFile: async () => false});
  const handler = createEmacsLinkHandler({openFile: f.openFile,
    terminalFolder: async () => {fallback++; return "/work/build";}, spaceFolder: () => "/other"});
  await assert.rejects(handler(click()), /远端文件不存在/);
  assert.equal(f.calls.length, 0); assert.equal(fallback, 1);
});
test("yun-pc/t1 relative links use verified foreground cwd instead of stale launch cwd", async () => {
  const f = fixture(), c = click("./native/code.cpp:88");
  c.source.cwd = "/home/yun"; c.source.terminal = "yun-pc/t1";
  const handler = createEmacsLinkHandler({openFile: f.openFile,
    terminalFolder: async (terminal, machine) => {
      assert.equal(terminal, "yun-pc/t1"); assert.equal(machine, "yun-pc");
      return "/home/yun/space/spatial_runtime/.trae/worktrees/hwasan-one-click";
    }});
  await handler(c);
  assert.deepEqual(f.checks, [["/home/yun/space/spatial_runtime/.trae/worktrees/hwasan-one-click/native/code.cpp", "yun-pc"]]);
});
test("cwd fallback stays bound to the clicked terminal despite asynchronous context mutation", async () => {
  const f = fixture(), c = click("./code.cpp:5"), queried = [];
  c.source.cwd = null;
  const handler = createEmacsLinkHandler({openFile: f.openFile,
    spaceFolder: (space, machine) => { assert.equal(space, "s1"); assert.equal(machine, "yun-pc"); return "/initial"; },
    terminalFolder: async (...args) => {
      queried.push(args); c.source.machine = "other"; c.source.terminal = "other/t3";
      c.link.raw = "/other/file.cpp:9"; await Promise.resolve(); return "/foreground";
    }});
  await handler(c);
  assert.deepEqual(queried, [["yun-pc/t2k", "yun-pc"]]);
  assert.deepEqual(f.checks, [["/foreground/code.cpp", "yun-pc"]]);
  assert.equal(f.calls[0][1].at(-2), "+5");
});
test("absolute paths need no cwd; missing relative cwd produces an error", async () => {
  const f = fixture(), c = click("/work/code.cpp"); c.source.cwd = null;
  await f.handler(c);
  await assert.rejects(f.handler({...c, link: {...c.link, raw: "./code.cpp"}}), /绝对路径/);
});
test("remote Markdown uses TRAMP like code and media preserves existing handling", async () => {
  const f = fixture();
  for (const raw of ["./doc.md:88", "./doc.markdown"]) assert.equal(await f.handler(click(raw)), "handled");
  assert.equal(f.calls[0][1].at(-1), "/ssh:yun-pc:/work/build/doc.md");
  assert.equal(f.calls[0][1].at(-2), "+88");
  assert.equal(f.calls[1][1].at(-1), "/ssh:yun-pc:/work/build/doc.markdown");
  for (const raw of ["/work/image.png", "/work/report.html", "/work/report.pdf"]) {
    assert.equal(await f.handler(click(raw)), "pass");
  }
  assert.equal(f.checks.length, 2);
});
test("diagnostic ranges, punctuation and Herdr coordinates resolve consistently", () => {
  for (const raw of ["./code.cpp:88:7。", "(./code.cpp:88:7)", "（./code.cpp:88:7）"]) {
    assert.deepEqual(parseRemoteLink({raw}), {path: "./code.cpp", line: 88, column: 7});
  }
  assert.equal(parseRemoteLink({raw: "./code.cpp#L88-L99"}).line, 88);
  assert.equal(parseRemoteLink({raw: "./code.cpp:88-99"}).line, 88);
  assert.deepEqual(parseRemoteLink({raw: "./code.cpp:88:7", line: 5, column: 2}), {path: "./code.cpp", line: 5, column: 2});
  assert.equal(resolveRemotePath("../../code.cpp", "/work/build"), "/code.cpp");
});
test("file URIs decode filenames without creating coordinates or accepting another authority", () => {
  assert.deepEqual(parseRemoteLink({raw: "file:///work/a%20b.cpp", line: 8}), {path: "/work/a b.cpp", line: undefined, column: undefined});
  for (const raw of ["file://evil/work/a.cpp", "file:///work/a%00.cpp", "file:///work/a%2fb.cpp", "file:///work/a.cpp#L9", "./bad\n.cpp", "https://evil/a.cpp"]) {
    assert.throws(() => parseRemoteLink({raw}));
  }
});
test("offline Core or failed local server stops dispatch without launching a second editor", async () => {
  const offline = fixture({isFile: async () => {throw new Error("Core disconnected");}});
  await assert.rejects(offline.handler(click()), /Core disconnected/); assert.equal(offline.calls.length, 0);
  const server = fixture({exec: async () => ({code: 1, stderr: "server missing"})});
  await assert.rejects(server.handler(click()), /server missing/);
});
