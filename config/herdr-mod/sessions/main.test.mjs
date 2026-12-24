import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import * as model from "./session-model.js";
import { createBackend, validateResponse } from "./session-backends.js";

const id = "01a1e430-bb9e-76d1-b5aa-4b6200e8ed6a";
const row = {
  cli: "traex",
  id,
  title: "task",
  cwd: "/work",
  machine: null,
  capabilities: {
    resume: true,
    delete: true,
    archive: true,
    metadata: true,
    fork: [],
  },
  resume_command: ["traecli", "resume", id],
};
const source = readFileSync(new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import[\s\S]*?;\n/gm, "")
  .replace("export default class Sessions", "class Sessions");
function fixture(
  impl = async () => ({
    schema_version: 1,
    sessions: [],
    warnings: [],
    meta: { total: 0, next_offset: null },
  }),
) {
  const calls = [],
    jobs = [],
    timers = [],
    runs = [];
  const space = {
    id: "space",
    name: "Project",
    active: true,
    folder: "/work",
    machine: null,
    tabs: [{ id: "tab" }],
  };
  let terminalList = [],
    paneList = [],
    focus = {};
  const Sessions = runInNewContext(source + "\nSessions;", {
    View: class {},
    ...model,
    createBackend,
    spaces: () => [space],
    panes: () => paneList,
    terminals: () => terminalList,
    focused: () => focus,
    exec: async (...args) => ({ code: 0, stdout: "{}" }),
    run: (...args) => runs.push(args),
  });
  const view = new Sessions();
  Object.assign(view, {
    backend: {
      request: async (c, r, cx) => {
        calls.push({ context: c, request: r });
        return impl(c, r, cx);
      },
    },
    query: { value: () => "", focus() {} },
    renameInput: { value: () => "", set_value() {}, focus() {} },
    sessions: [row],
    providers: Object.keys(model.CLI_META),
    scanGeneration: 0,
    focusGeneration: 0,
    loading: false,
    refreshPending: false,
    showArchived: false,
    showHidden: false,
    scope: "space",
    cli: "all",
    at: 0,
    total: 1,
    nextOffset: null,
    actionKey: null,
    currentKey: null,
    contextKey: model.contextKey(model.activeContext([space], [])),
  });
  const cx = {
    notify() {},
    write_to_clipboard() {},
    timer: {
      after(ms, fn) {
        timers.push({ ms, fn });
      },
    },
    spawn(fn) {
      jobs.push(fn(cx));
    },
  };
  async function drain() {
    while (jobs.length) await jobs.shift();
  }
  return {
    view,
    cx,
    calls,
    space,
    runs,
    timers,
    drain,
    setTerminals(v) {
      terminalList = v;
    },
    setPanes(v) {
      paneList = v;
    },
    setFocus(v) {
      focus = v;
    },
  };
}
const live = (machine = null, cli = "traex", session = id) => ({
  address: machine ? `${machine}/t1` : "t1",
  state: "live",
  foreground: { argv: [cli === "traex" ? "traecli" : cli, "resume", session] },
  program: { agent: true, shell: false },
});

test("identity distinguishes host and agent, including a machine named local", () => {
  assert.notEqual(
    model.sessionKey(row),
    model.sessionKey({ ...row, machine: "local" }),
  );
  assert.notEqual(
    model.sessionKey(row),
    model.sessionKey({ ...row, cli: "codex" }),
  );
});
test("directory boundary and root normalization", () => {
  assert(model.containsPath("/work/api", "/work/api/sub"));
  assert(!model.containsPath("/work/api", "/work/api-old"));
  assert(model.containsPath("/", "/work"));
  assert.equal(model.normalizePath("/"), "/");
});
test("open session matches host and agent, not just ID", () => {
  assert.equal(
    model.findOpen(row, [live("remote"), live(null, "codex")]),
    null,
  );
  assert.equal(model.findOpen(row, [live()]).address, "t1");
});
test("exited shell and fork parent do not count as open", () => {
  assert.equal(
    model.findOpen(row, [
      { ...live(), foreground: { argv: ["bash"] }, program: { shell: true } },
    ]),
    null,
  );
  const claude = { ...row, cli: "claude" };
  assert.equal(
    model.findOpen(claude, [
      {
        ...live(null, "claude"),
        foreground: { argv: ["claude", "--resume", id, "--fork-session"] },
      },
    ]),
    null,
  );
});
test("arbitrary task text with ID is not a resume match", () => {
  assert(!model.runsSession(["traecli", "run", id], row));
});
test("labels match logical IDs while session is a live agent", () => {
  const t = {
    ...live(),
    foreground: { argv: ["traecli"] },
    labels: { "sessions.agent": "traex", "sessions.id": id },
  };
  assert.equal(model.findOpen(row, [t]), t);
});
test("longest matching Space stays on captured host", () => {
  const all = [
    { id: "local", machine: null, folder: "/work/api", tabs: [] },
    { id: "remote", machine: "r", folder: "/work", tabs: [] },
    { id: "remote-nested", machine: "r", folder: "/work/api", tabs: [] },
  ];
  assert.equal(
    model.bestSpace({ ...row, machine: "r", cwd: "/work/api/src" }, all, []).id,
    "remote-nested",
  );
});
test("resume uses backend argv and inserts Codex no-daemon", () => {
  const argv = model.resumeArgv({
    ...row,
    cli: "codex",
    resume_command: ["codex", "resume", id],
  });
  assert.deepEqual(argv, ["codex", "--no-daemon", "resume", id]);
  assert.deepEqual(
    model.resumeArgv({ ...row, resume_command: ["sh", "-c", "bad"] }),
    [],
  );
});
test("resume jumps to existing terminal without directory checks or a new tab", async () => {
  const f = fixture();
  f.setTerminals([live()]);
  f.setPanes([{ terminal: "t1", pane: "pane", tab: "tab" }]);
  f.view.resume(row, f.cx);
  await f.drain();
  assert.equal(f.calls.length, 0);
  assert.deepEqual(
    f.runs.map((r) => r[0]),
    ["space.select", "tab.select", "pane.focus"],
  );
});
test("async directory check never follows newly focused machine", async () => {
  let finish;
  const pending = new Promise((r) => (finish = r));
  const f = fixture(() => pending);
  f.space.machine = "remote";
  const s = { ...row, id: "remote-launch", machine: "remote" };
  f.view.resume(s, f.cx);
  f.space.machine = null;
  finish({ schema_version: 1, exists: true });
  await f.drain();
  assert.equal(f.calls[0].context.machine, "remote");
  assert.equal(f.runs.find((r) => r[0] === "space.new")[1].machine, "remote");
});
test("missing cwd keeps failed resume visible and creates no terminal", async () => {
  const f = fixture(async () => ({ exists: false }));
  f.view.resume({ ...row, id: "gone" }, f.cx);
  await f.drain();
  assert.equal(f.runs.length, 0);
  assert.match(f.view.actionError, /目录不存在/);
});
test("deletion needs two clicks and passes logical ID", async () => {
  const f = fixture();
  f.view.requestDelete(row, f.cx);
  assert.equal(f.calls.length, 0);
  f.view.requestDelete(row, f.cx);
  await f.drain();
  assert.equal(f.calls[0].request.id, id);
  assert.equal(f.calls[0].request.op, "mutate");
  assert.equal(f.calls[0].request.action, "delete");
});
test("official dependency rejection retains row and error", async () => {
  const f = fixture(async () => {
    throw new Error("history is referenced");
  });
  f.view.requestDelete(row, f.cx);
  f.view.requestDelete(row, f.cx);
  await f.drain();
  assert.equal(f.view.sessions.length, 1);
  assert.match(f.view.actionError, /referenced/);
});
test("native mutation disallowed for all open sessions and remote, metadata remains remote", async () => {
  const f = fixture();
  f.setTerminals([live()]);
  f.view.manageSession(row, "archive", f.cx);
  assert.equal(f.calls.length, 0);
  f.setTerminals([]);
  const remote = { ...row, machine: "remote" };
  f.view.requestDelete(remote, f.cx);
  f.view.manageSession(remote, "archive", f.cx);
  assert.equal(f.calls.length, 0);
  f.view.manageSession(remote, "pin", f.cx);
  await f.drain();
  assert.equal(f.calls[0].context.machine, "remote");
});
test("late list response cannot overwrite another host", async () => {
  let finish;
  const f = fixture(() => new Promise((r) => (finish = r)));
  f.view.refresh(f.cx);
  f.space.machine = "remote";
  f.view.scanGeneration++;
  finish({
    sessions: [{ ...row, title: "old" }],
    meta: { total: 1 },
    warnings: [],
  });
  await f.drain();
  assert.equal(f.view.sessions[0].title, "task");
});
test("periodic ticks do not queue slow scans", async () => {
  let finish;
  const f = fixture(() => new Promise((r) => (finish = r)));
  f.view.refresh(f.cx);
  f.view.refresh(f.cx, true);
  finish({ sessions: [], meta: { total: 0 }, warnings: [] });
  await f.drain();
  assert.equal(f.calls.length, 1);
});
test("query range sent to backend before pagination, append deduplicates", async () => {
  const f = fixture(async () => ({
    sessions: [row, { ...row, id: "next" }],
    meta: { total: 3, next_offset: null },
    warnings: [],
  }));
  f.view.nextOffset = 60;
  f.view.refresh(f.cx, false, true);
  await f.drain();
  assert.deepEqual(Array.from(f.calls[0].request.roots), ["/work"]);
  assert.equal(f.calls[0].request.offset, 60);
  assert.equal(f.view.sessions.length, 2);
});
test("fork launch failure retries saved result, never re-creates", async () => {
  let forks = 0,
    dirChecks = 0;
  const f = fixture(async (_c, r) => {
    if (r.op === "fork") {
      forks++;
      return {
        created: true,
        cwd: "/work",
        launch_command: ["codex", "resume", "child"],
        session: { ...row, id: "child", cli: "codex" },
      };
    }
    if (r.op === "list")
      return { sessions: [], meta: { total: 0 }, warnings: [] };
    dirChecks++;
    return { exists: dirChecks > 1 };
  });
  f.view.fork = {
    session: row,
    to: "codex",
    context: { machine: "remote" },
    operationId: id,
    preview: {},
    busy: false,
    result: null,
  };
  f.view.performFork(f.cx);
  await f.drain();
  assert(f.view.fork.result);
  f.view.performFork(f.cx);
  await f.drain();
  assert.equal(forks, 1);
  assert.equal(dirChecks, 2);
  assert.equal(f.view.fork, null);
});
test("fork launch sends exactly one Codex no-daemon option to the new terminal", async () => {
  const cases = [
    [null, ["codex", "resume", "child"], "tab.new"],
    ["remote", ["codex", "resume", "child"], "space.new"],
    [null, ["codex", "--no-daemon", "resume", "child"], "tab.new"],
  ];
  for (const [machine, launch_command, name] of cases) {
    const f = fixture(async (_c, r) => {
      if (r.op === "fork")
        return {
          created: true,
          cwd: "/work",
          launch_command,
          session: { ...row, id: "child", cli: "codex" },
        };
      if (r.op === "list") return { sessions: [], meta: { total: 0 }, warnings: [] };
      return { exists: true };
    });
    f.view.fork = {
      session: row,
      to: "codex",
      context: { machine },
      operationId: id,
      preview: {},
      busy: false,
      result: null,
    };
    f.view.performFork(f.cx);
    await f.drain();
    assert.equal(f.view.fork, null);
    const launch = f.runs.find((r) => r[0] === name);
    assert.deepEqual(launch[1].argv, ["codex", "--no-daemon", "resume", "child"]);
  }
});
test("helper protocol schema and cursor validation", () => {
  assert.throws(() => validateResponse({ schema_version: 2 }, { op: "probe" }));
  assert.throws(() =>
    validateResponse(
      { schema_version: 1, sessions: [], meta: { total: 3, next_offset: 10 } },
      { op: "list", offset: 10 },
    ),
  );
});
test("transport serializes on one host and preserves positional payload", async () => {
  const active = new Map(),
    max = new Map(),
    calls = [];
  const backend = createBackend(async (command, args, options) => {
    calls.push({ command, args, options });
    const key = options.on;
    active.set(key, (active.get(key) ?? 0) + 1);
    max.set(key, Math.max(max.get(key) ?? 0, active.get(key)));
    await new Promise((r) => setImmediate(r));
    active.set(key, active.get(key) - 1);
    return { code: 0, stdout: '{"schema_version":1}' };
  });
  const cx = { timer: { after() {} } };
  await Promise.all([
    backend.request(
      { machine: "r" },
      { op: "probe", title: "`secret` $(x) space" },
      cx,
    ),
    backend.request({ machine: "r" }, { op: "probe" }, cx),
    backend.request({ machine: null }, { op: "probe" }, cx),
  ]);
  assert.equal(max.get("r"), 1);
  assert.equal(calls[0].options.on, "r");
  assert.equal(JSON.parse(calls[0].args.at(-1)).title, "`secret` $(x) space");
});
test("transport times out disconnected calls and unblocks host queue", async () => {
  let first = true;
  const timers = [];
  const backend = createBackend(async () =>
    first
      ? ((first = false), new Promise(() => {}))
      : { code: 0, stdout: '{"schema_version":1}' },
  );
  const cx = {
    timer: {
      after(_ms, fn) {
        timers.push(fn);
      },
    },
  };
  const pending = backend.request(
    { machine: "timeout-host" },
    { op: "probe" },
    cx,
  );
  const rejected = assert.rejects(pending, /超时/);
  await new Promise((r) => setImmediate(r));
  timers[0]();
  await rejected;
  assert.equal(
    (await backend.request({ machine: "timeout-host" }, { op: "probe" }, cx))
      .schema_version,
    1,
  );
});

test('directory continue button opens the searchable picker without auto-resume', () => {
  const f = fixture();
  f.view.continueHere(f.cx);
  assert.equal(f.calls.length, 0);
  assert.equal(f.runs.length, 1);
  assert.equal(f.runs[0][0], 'mod.open');
  assert.equal(f.runs[0][1].name, 'sessions-continue');
});
