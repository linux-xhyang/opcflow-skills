import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
import * as model from "../sessions/session-model.js";

const source = readFileSync(new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import[\s\S]*?;\n/gm, "")
  .replace("export default class Continue", "class Continue");
const row = {
  cli: "traex",
  id: "01a1e430-bb9e-76d1-b5aa-4b6200e8ed6a",
  title: "directory session",
  cwd: "/work/api",
  resume_command: ["traecli", "resume", "01a1e430-bb9e-76d1-b5aa-4b6200e8ed6a"],
  capabilities: { resume: true },
};
function fixture(impl) {
  const runs = [],
    calls = [],
    jobs = [],
    inputs = [],
    texts = [],
    timers = [];
  const spaces = [
    {
      id: "r/space",
      machine: "r",
      active: true,
      name: "api",
      folder: "/work/api",
      tabs: [{ id: "r/tab" }],
    },
  ];
  const pane = {
    pane: "r/pane",
    terminal: "r/t1",
    tab: "r/tab",
    cwd: "/work/api",
  };
  const builder = () =>
    new Proxy(
      {},
      {
        get(_target, key) {
          return (...args) => {
            if (key === "child" && typeof args[0] === "string")
              texts.push(args[0]);
            return builder();
          };
        },
      },
    );
  const makeInput = () => {
    let value = "";
    const handlers = {};
    return {
      value: () => value,
      set_value(v) {
        value = v;
      },
      focus() {},
      on(event, fn) {
        handlers[event] = fn;
      },
      handlers,
    };
  };
  const backend = {
    request: async (c, r, cx) => {
      calls.push({ context: c, request: r });
      return impl
        ? impl(c, r)
        : r.op === "directory"
          ? { exists: true }
          : r.op === "continue"
            ? { session: row }
            : {
                sessions: [row],
                meta: { total: 1, next_offset: null },
                warnings: [],
              };
    },
  };
  const Continue = runInNewContext(source + "\nContinue;", {
    View: class {},
    div: builder,
    h_flex: builder,
    v_flex: builder,
    Input: {
      new(state) {
        inputs.push(state);
        return builder();
      },
    },
    InputState: { new: makeInput },
    ...model,
    spaces: () => spaces,
    panes: () => [pane],
    focused: () => ({
      pane: pane.pane,
      terminal: pane.terminal,
      cwd: pane.cwd,
    }),
    terminals: () => [],
    checking: () => false,
    createBackend: () => backend,
    exec: async () => ({ code: 0 }),
    run: (...args) => runs.push(args),
    props: () => ({ overlay: "sessions-continue" }),
    closeOverlay: () => {},
    theme: () => ({}),
  });
  const view = new Continue();
  const cx = {
    notify() {},
    stop_propagation() {},
    timer: {
      after(ms, fn) {
        timers.push({ ms, fn });
      },
    },
    spawn(fn) {
      jobs.push(fn(cx));
    },
  };
  const drain = async () => {
    while (jobs.length) await jobs.shift();
  };
  return { view, cx, runs, calls, inputs, texts, spaces, drain, timers };
}

test("opening Continue shows editable search and candidate sessions without auto-launch", async () => {
  const f = fixture();
  f.view.init({}, f.cx);
  await f.drain();
  f.view.render(f.cx);
  assert.equal(
    f.inputs.length,
    1,
    "Continue must render an editable search input",
  );
  assert(
    f.texts.includes(row.title),
    "Continue must render candidate session rows",
  );
  assert.equal(
    f.runs.length,
    0,
    "Opening the picker must wait for explicit selection",
  );
  assert.equal(f.calls[0].context.machine, "r");
});

test("empty current directory falls back to parent and renders parent candidates", async () => {
  const f = fixture((_c, r) =>
    r.roots?.[0] === "/work/api"
      ? { sessions: [], meta: { total: 0 }, warnings: [] }
      : {
          sessions: [{ ...row, cwd: "/work" }],
          meta: { total: 1 },
          warnings: [],
        },
  );
  f.view.init({}, f.cx);
  await f.drain();
  f.view.render(f.cx);
  assert.equal(f.view.root, "/work");
  assert.equal(f.view.rows.length, 1);
  assert.deepEqual(
    f.calls.map((c) => c.request.roots[0]),
    ["/work/api", "/work"],
  );
  assert(f.calls.every((c) => c.context.machine === "r"));
  assert.equal(f.runs.length, 0);
});
test("typing searches chosen directory on the captured remote machine", async () => {
  const f = fixture();
  f.view.init({}, f.cx);
  await f.drain();
  f.spaces[0].machine = null;
  f.view.query.set_value("needle");
  f.view.query.handlers.change({}, f.cx);
  f.timers.at(-1).fn(f.cx);
  await f.drain();
  const last = f.calls.at(-1);
  assert.equal(last.request.query, "needle");
  assert.equal(last.request.exact_roots, true);
  assert.equal(last.context.machine, "r");
  assert.equal(last.request.roots[0], "/work/api");
  assert.equal(f.runs.length, 0);
});
test("helper failure retains editable input and visible error without launching", async () => {
  const f = fixture(() => {
    throw new Error("remote unavailable");
  });
  f.view.init({}, f.cx);
  await f.drain();
  f.view.render(f.cx);
  assert.equal(f.inputs.length, 1);
  assert.match(f.view.error, /remote unavailable/);
  assert.equal(f.runs.length, 0);
});
test("only explicit selection restores the selected session", async () => {
  const f = fixture();
  f.view.init({}, f.cx);
  await f.drain();
  assert.equal(f.runs.length, 0);
  f.view.query.handlers.submit({}, f.cx);
  await f.drain();
  const newTab = f.runs.find(([command]) => command === "tab.new");
  assert(newTab);
  assert.equal(newTab[1].space, "r/space");
  assert.equal(newTab[1].argv[2], row.id);
});
