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
// A manual clock for backend timers. `advance` fires due timers in time order.
function clockCx() {
  let now = 0;
  const timers = [],
    fired = [];
  const cx = {
    timer: {
      after(ms, fn, opts) {
        const timer = {
          at: now + ms,
          fn,
          opts,
          cancelled: false,
          cancel() {
            this.cancelled = true;
          },
        };
        timers.push(timer);
        return timer;
      },
    },
  };
  const settle = () => new Promise((r) => setImmediate(r));
  async function advance(ms) {
    // Let requests launched by earlier ticks start before choosing timers.
    await settle();
    const until = now + ms;
    for (;;) {
      const due = timers
        .filter((t) => !t.cancelled && t.at <= until)
        .sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      now = due.at;
      deliver(due);
      await settle();
      await settle();
    }
    now = until;
    await settle();
  }
  function deliver(timer) {
    timer.cancelled = true;
    fired.push(timer.at);
    timer.fn();
  }
  // Time passes without delivering any timer.
  async function jump(ms) {
    await settle();
    now += ms;
    await settle();
  }
  // Delivers the timers due at `at` now, even if that moment has passed.
  async function deliverLate(at) {
    await settle();
    for (const timer of timers.filter((t) => !t.cancelled && t.at === at)) {
      deliver(timer);
      await settle();
      await settle();
    }
    await settle();
  }
  return { cx, timers, fired, advance, jump, deliverLate, now: () => now };
}
// Follows a promise without waiting for it: read `status` at any moment.
const watch = (promise) => {
  const state = { status: "pending" };
  promise.then(
    (value) => Object.assign(state, { status: "fulfilled", value }),
    (error) => Object.assign(state, { status: "rejected", error }),
  );
  return state;
};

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
      after(ms, fn) {
        timers.push({ ms, fn });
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
  // Time passes in order: the host timeout releases the queue before the deadline.
  timers.sort((a, b) => a.ms - b.ms).forEach((timer) => timer.fn());
  await rejected;
  assert.equal(
    (await backend.request({ machine: "timeout-host" }, { op: "probe" }, cx))
      .schema_version,
    1,
  );
});

test("backend timers outlive the view and are cancelled once the request settles", { timeout: 5000 }, async () => {
  const clock = clockCx();
  const backend = createBackend(async () => ({ code: 0, stdout: '{"schema_version":1}' }));
  assert.equal((await backend.request({ machine: "m" }, { op: "probe" }, clock.cx)).schema_version, 1);
  assert.ok(clock.timers.length >= 1);
  assert.ok(clock.timers.every((timer) => timer.opts?.owner === null && timer.cancelled));
});

test("queue wait is bounded and a request timed out in the queue never launches", { timeout: 5000 }, async () => {
  const clock = clockCx(),
    launches = [];
  let calls = 0;
  const backend = createBackend(async (_command, _args, options) => {
    launches.push({ on: options.on, at: clock.now() });
    // The first two commands hang; the third answers.
    return ++calls < 3
      ? new Promise(() => {})
      : { code: 0, stdout: '{"schema_version":1,"sessions":[],"meta":{"total":0,"next_offset":null}}' };
  });
  const request = () => backend.request({ machine: "m" }, { op: "list" }, clock.cx);
  const first = watch(request());
  await clock.advance(1000);
  assert.deepEqual(launches.map((l) => l.at), [0]);
  // Two more requests wait behind the first, whose command hangs.
  const second = watch(request()),
    third = watch(request());
  // At 33s the first caller times out and its gate opens: the second request
  // launches with 1s left, the third keeps waiting.
  await clock.advance(32000);
  assert.deepEqual(launches.map((l) => l.at), [0, 33000]);
  assert.equal(first.status, "rejected");
  assert.match(String(first.error), /超时/);
  assert.equal(second.status, "pending");
  assert.equal(third.status, "pending");
  // At 34s both waiting callers time out. The second is already running; the third is
  // still queued and must never launch.
  await clock.advance(1000);
  for (const state of [second, third]) {
    assert.equal(state.status, "rejected");
    assert.match(String(state.error), /超时/);
  }
  assert.ok(clock.timers.every((timer) => timer.opts?.owner === null));
  // A request arriving after that still waits behind the running second
  // command and the abandoned third one, then completes.
  const fourth = watch(request());
  await clock.advance(31999);
  assert.deepEqual(launches.map((l) => l.at), [0, 33000]);
  assert.equal(fourth.status, "pending");
  await clock.advance(1);
  assert.deepEqual(launches.map((l) => l.at), [0, 33000, 66000]);
  assert.equal(fourth.status, "fulfilled");
  assert.equal(fourth.value.schema_version, 1);
  assert.ok(clock.timers.every((timer) => timer.cancelled));
});

test("a queued request past its deadline never launches when the queue opens before its timer", { timeout: 5000 }, async () => {
  const clock = clockCx(),
    launches = [];
  const realNow = Date.now;
  // The backend reads the wall clock, so it follows the manual clock here.
  Date.now = () => 1700000000000 + clock.now();
  try {
    let calls = 0;
    const backend = createBackend(async (_command, _args, options) => {
      launches.push({ on: options.on, at: clock.now() });
      // The first command hangs; a mutation would answer at once.
      return ++calls === 1
        ? new Promise(() => {})
        : { code: 0, stdout: '{"schema_version":1}' };
    });
    const request = (op) => backend.request({ machine: "late" }, { op }, clock.cx);
    const first = watch(request("probe"));
    await clock.advance(5);
    // The mutation is due at 33005ms.
    const mutation = watch(request("mutate"));
    // At 33010ms the first request's deadline and gate are delivered, and the
    // promise continuations run. The mutation's own timer is still not delivered.
    await clock.jump(33005);
    await clock.deliverLate(33000);
    assert.equal(first.status, "rejected");
    assert.deepEqual(launches.map((l) => l.at), [0]);
    assert.equal(mutation.status, "rejected");
    assert.match(String(mutation.error), /会话请求超时，请检查目标机器连接/);
    assert.equal(clock.fired.includes(33005), false);
    // The next same-host request starts and completes.
    const next = watch(request("probe"));
    await clock.advance(0);
    assert.deepEqual(launches.map((l) => l.at), [0, 33010]);
    assert.equal(next.status, "fulfilled");
    assert.equal(next.value.schema_version, 1);
    assert.ok(clock.timers.every((timer) => timer.cancelled));
  } finally {
    Date.now = realNow;
  }
});

test("a caller that timed out keeps its host gate until its command settles", { timeout: 5000 }, async () => {
  for (const finish of ["resolve", "reject", "never"]) {
    const clock = clockCx(),
      launches = [];
    let calls = 0,
      end;
    const backend = createBackend(async () => {
      launches.push(clock.now());
      // The first command hangs for good, the second ends when `end` is
      // called, and later commands answer.
      if (++calls === 1) return new Promise(() => {});
      if (calls === 2)
        return new Promise((resolve, reject) => {
          end =
            finish === "reject"
              ? () => reject(new Error("helper failed"))
              : () => resolve({ code: 0, stdout: '{"schema_version":1}' });
        });
      return { code: 0, stdout: '{"schema_version":1}' };
    });
    const request = () =>
      backend.request({ machine: finish }, { op: "mutate", action: "rename" }, clock.cx);
    const first = watch(request());
    await clock.advance(1000);
    const second = watch(request());
    // The second request spends 32s of its 33s in the queue, launches at 33s
    // and times out at 34s, while its mutation is still running.
    await clock.advance(33000);
    assert.deepEqual(launches, [0, 33000]);
    assert.equal(first.status, "rejected");
    assert.equal(second.status, "rejected");
    const third = watch(request());
    await clock.advance(6000);
    // The next same-host request must not overlap that running mutation.
    assert.deepEqual(launches, [0, 33000]);
    assert.equal(third.status, "pending");
    if (finish !== "never") end();
    await clock.advance(0);
    if (finish === "never") {
      // Nothing settles the command: the gate opens 33s after its launch.
      assert.deepEqual(launches, [0, 33000]);
      await clock.advance(26000);
    }
    assert.deepEqual(launches, [0, 33000, finish === "never" ? 66000 : 40000]);
    assert.equal(third.status, "fulfilled");
    assert.equal(third.value.schema_version, 1);
    assert.ok(clock.timers.every((timer) => timer.cancelled));
  }
});

test("a failed or invalid command releases the host queue for the next request", { timeout: 5000 }, async () => {
  const unhandled = [];
  const listener = (reason) => unhandled.push(reason);
  process.on("unhandledRejection", listener);
  try {
    const clock = clockCx(),
      replies = [
        [{ code: 1, stderr: "helper failed\n" }, /helper failed/],
        // A list response without a sessions field.
        [{ code: 0, stdout: '{"schema_version":1}' }, /会话列表响应格式无效/],
        [new Error("exec failed"), /exec failed/],
        [
          { code: 0, stdout: '{"schema_version":1,"sessions":[],"meta":{"total":0,"next_offset":null}}' },
          null,
        ],
      ];
    let calls = 0;
    const backend = createBackend(async () => {
      const reply = replies[calls++][0];
      if (reply instanceof Error) throw reply;
      return reply;
    });
    for (const [index, [, error]] of replies.entries()) {
      const state = watch(backend.request({ machine: "errors" }, { op: "list" }, clock.cx));
      await clock.advance(0);
      assert.equal(calls, index + 1, "the next request starts");
      if (error) {
        assert.equal(state.status, "rejected");
        assert.match(String(state.error), error);
      } else {
        assert.equal(state.status, "fulfilled");
        assert.equal(state.value.schema_version, 1);
      }
    }
    await new Promise((r) => setImmediate(r));
    assert.deepEqual(unhandled, []);
    assert.ok(clock.timers.every((timer) => timer.cancelled));
  } finally {
    process.off("unhandledRejection", listener);
  }
});

test('directory continue button opens the searchable picker without auto-resume', () => {
  const f = fixture();
  f.view.continueHere(f.cx);
  assert.equal(f.calls.length, 0);
  assert.equal(f.runs.length, 1);
  assert.equal(f.runs[0][0], 'mod.open');
  assert.equal(f.runs[0][1].name, 'sessions-continue');
});
