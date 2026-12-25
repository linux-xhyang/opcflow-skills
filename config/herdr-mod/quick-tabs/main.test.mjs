import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "")
  .replace("export default class Tabs", "class Tabs");

function element(kind, registry, built = []) {
  const state = { kind, calls: [], childNodes: [] };
  built.push(state);
  let proxy;
  proxy = new Proxy(state, {
    get(target, property) {
      if (property in target) return target[property];
      return (...args) => {
        target.calls.push({ method: property, args });
        if (property === "id") registry.set(args[0], proxy);
        if (property === "child") target.childNodes.push(args[0]);
        if (property === "children") target.childNodes.push(...args[0]);
        if (property === "when" && args[0]) args[1](proxy);
        return proxy;
      };
    },
  });
  return proxy;
}

test("Flow roles button dispatches native mod.open independently from panels", () => {
  const registry = new Map();
  const runs = [];
  const Tabs = runInNewContext(`${source}\nTabs;`, {
    View: class {},
    div: () => element("div", registry),
    h_flex: () => element("h_flex", registry),
    svg: () => element("svg", registry),
    image: () => element("image", registry),
    spaces: () => [{ id: "space", active: true, tabs: [] }],
    panes: () => [],
    run: (...args) => runs.push(args),
    openOverlay() {},
    theme: () => ({
      dim: "dim", hover: "hover", foreground: "foreground", chrome: "chrome",
      border: "border", muted: "muted", selected: "selected", raised: "raised",
    }),
    window: () => ({ platform: "macos", titlebar: "native", fullscreen: false, buttons: false }),
    layout: () => ({ id: "root", children: [] }),
    settings: () => ({ zoom: 1 }),
  });
  const view = new Tabs();
  Object.assign(view, {
    pressed: null,
    scroll: { scroll_to_item() {} },
    panels: {},
    swipe: { acc: 0, steps: 0, at: 0, last: 0 },
  });

  view.render();
  const button = registry.get("flow-roles");
  assert(button, "Flow roles button should be rendered");
  const click = button.calls.find((call) => call.method === "on_click");
  assert(click, "Flow roles button should have an actual click callback");
  click.args[0]({}, { stop_propagation() {} });
  assert.equal(runs.length, 1);
  assert.equal(runs[0][0], "mod.open");
  assert.equal(runs[0][1].name, "flow-roles");
  assert.deepEqual(Object.keys(runs[0][1]), ["name"]);
  assert.match(source, /const PANELS = \["quick-commands", "files", "changes"\]/);
  assert.doesNotMatch(source, /const PANELS = \[[^\]]*flow-roles/);
});
// Values built inside the vm context have a different Array prototype, so
// they are compared by their JSON text.
const same = (actual, expected, message) => assert.equal(JSON.stringify(actual), JSON.stringify(expected), message);

// Mounts the real class with host mocks. `hc` and the active Space are supplied
// by each test; nothing here reaches a real Herdr or Core process.
function mount({ active, hc }) {
  const registry = new Map(), runs = [], notices = [], spawned = [], built = [];
  let current = active;
  const Tabs = runInNewContext(`${source}\nTabs;`, {
    View: class {},
    div: () => element("div", registry, built),
    h_flex: () => element("h_flex", registry, built),
    svg: () => element("svg", registry, built),
    image: () => element("image", registry, built),
    spaces: () => [current],
    panes: () => [],
    run: (...args) => runs.push(args),
    openOverlay() {},
    hc: (args) => hc(args),
    notify: (notice) => { notices.push(notice); return "notice"; },
    theme: () => ({
      dim: "dim", hover: "hover", foreground: "foreground", chrome: "chrome",
      border: "border", muted: "muted", selected: "selected", raised: "raised",
    }),
    window: () => ({ platform: "macos", titlebar: "native", fullscreen: false, buttons: false }),
    layout: () => ({ id: "root", children: [] }),
    settings: () => ({ zoom: 1 }),
  });
  const view = new Tabs();
  Object.assign(view, {
    pressed: null,
    scroll: { scroll_to_item() {} },
    panels: {},
    swipe: { acc: 0, steps: 0, at: 0, last: 0 },
  });
  view.render();
  // `cx` as the click handler sees it: `spawn` runs the task and keeps its promise.
  const cx = { stop_propagation() {}, spawn: (task) => { const done = Promise.resolve().then(() => task(cx)); spawned.push(done); return done; } };
  const tick = () => new Promise((r) => setImmediate(r));
  return {
    registry, runs, notices, cx, built,
    click: (id) => {
      const handler = registry.get(id)?.calls.find((call) => call.method === "on_click");
      assert.ok(handler, `${id} should have a click callback`);
      handler.args[0]({}, cx);
    },
    // Waits for every started task, then lets their continuations finish.
    settle: async () => { while (spawned.length) await Promise.all(spawned.splice(0)); await tick(); },
    switchTo: (space) => { current = space; },
  };
}
const space = (id, machine, folder) => ({ id, machine, folder, active: true, tabs: [] });
const LOCAL = space("space-local", null, "/Users/me/repo with 'quote' and $dollar");
const REMOTE = space("space-remote", "yun-pc", "/home/yun/space/repo");
const PROMPT = "Ready. Wait for the user's first instruction.";
const receipt = (address, sent = true) => ({ code: 0, stdout: JSON.stringify({ address, first_message: { sent } }), stderr: "" });
const keepCalls = (runs) => runs.filter(([name]) => name === "terminal.keep");
const otherCalls = (runs) => runs.filter(([name]) => name !== "terminal.keep");

test("Coordinator control sits after + and starts a Coordinator for a local Space without a tab", async () => {
  const calls = [];
  const app = mount({ active: LOCAL, hc: async (args) => { calls.push(args); return receipt("t9"); } });
  // The toolbar is the row that holds `+`; its children are in display order.
  const idOf = (node) => node?.calls?.find((call) => call.method === "id")?.args[0];
  const toolbar = app.built.find((node) => node.childNodes.some((child) => idOf(child) === "tab-new"));
  const order = toolbar.childNodes.map(idOf);
  assert.ok(order.includes("tab-new"), "+ is still rendered");
  assert.equal(order[order.indexOf("tab-new") + 1], "coordinator-start", "the control directly follows +");
  // A labelled text control, like the Flow roles and Specs controls beside it.
  const control = app.registry.get("coordinator-start");
  same(control.childNodes, ["Coordinator"], "the control is labelled with text");
  assert.ok(control.calls.some((call) => call.method === "h" && call.args[0] === 26), "same height as Flow roles");
  assert.ok(control.calls.some((call) => call.method === "text_size" && call.args[0] === 12), "same text size as Flow roles");
  app.click("coordinator-start");
  await app.settle();
  same(calls, [["run", "--json", "--bg", "--no-parent", "--cwd", LOCAL.folder, "coordinator", PROMPT]]);
  same(keepCalls(app.runs), [["terminal.keep", { terminal: "t9" }]]);
  same(otherCalls(app.runs), [], "no tab or space was created");
  same(app.notices, []);
});

test("Coordinator control passes --on and the remote folder for a remote Space", async () => {
  const calls = [];
  const app = mount({ active: REMOTE, hc: async (args) => { calls.push(args); return receipt("yun-pc/t4"); } });
  app.click("coordinator-start");
  await app.settle();
  same(calls, [["run", "--json", "--bg", "--no-parent", "--on", "yun-pc", "--cwd", REMOTE.folder, "coordinator", PROMPT]]);
  same(keepCalls(app.runs), [["terminal.keep", { terminal: "yun-pc/t4" }]]);
});

test("Coordinator control omits --cwd when the Space folder is empty", async () => {
  const calls = [];
  const app = mount({ active: space("space-home", "box", ""), hc: async (args) => { calls.push(args); return receipt("box/t1"); } });
  app.click("coordinator-start");
  await app.settle();
  same(calls, [["run", "--json", "--bg", "--no-parent", "--on", "box", "coordinator", PROMPT]]);
});

test("Coordinator control captures the Space at click time, not when hc answers", async () => {
  const calls = [];
  let answer;
  const app = mount({ active: LOCAL, hc: (args) => { calls.push(args); return new Promise((r) => { answer = r; }); } });
  app.click("coordinator-start");
  await new Promise((r) => setImmediate(r));
  assert.equal(calls.length, 1, "hc is called at once");
  app.switchTo(REMOTE);
  answer(receipt("t9"));
  await app.settle();
  same(calls[0].slice(0, 6), ["run", "--json", "--bg", "--no-parent", "--cwd", LOCAL.folder]);
});

test("Coordinator control leaves the terminal headless with a keep action when the Space changed", async () => {
  for (const next of [REMOTE, { ...LOCAL, id: "space-other" }, { ...LOCAL, machine: "box" }]) {
    let answer;
    const app = mount({ active: LOCAL, hc: () => new Promise((r) => { answer = r; }) });
    app.click("coordinator-start");
    await new Promise((r) => setImmediate(r));
    app.switchTo(next);
    answer(receipt("t9"));
    await app.settle();
    same(app.runs, [], `no keep after switching to ${next.id}`);
    assert.equal(app.notices.length, 1);
    assert.equal(app.notices[0].level, "info");
    same(app.notices[0].action, { name: "terminal.keep", args: { terminal: "t9" } });
  }
});

test("Coordinator control accepts native remote addresses with dotted or IP machine names", async () => {
  // `hc run --on` returns `machine/tN`; the machine name may be an IP literal or a dotted host.
  for (const [machine, address] of [["192.0.2.12", "192.0.2.12/t4"], ["box.example.internal", "box.example.internal/t17"], ["yun-pc", "yun-pc/t4"]]) {
    const calls = [];
    const app = mount({ active: space("space-remote", machine, "/srv/app"), hc: async (args) => { calls.push(args); return receipt(address); } });
    app.click("coordinator-start");
    await app.settle();
    same(calls, [["run", "--json", "--bg", "--no-parent", "--on", machine, "--cwd", "/srv/app", "coordinator", PROMPT]], machine);
    same(keepCalls(app.runs), [["terminal.keep", { terminal: address }]], `${machine}: the address is attached as returned`);
    same(app.notices, [], machine);
  }
});

test("Coordinator control rejects an address from a machine other than the one it launched on", async () => {
  for (const address of ["other-box/t4", "192.0.2.99/t4", "t4"]) {
    const app = mount({ active: REMOTE, hc: async () => receipt(address) });
    app.click("coordinator-start");
    await app.settle();
    same(app.runs, [], address);
    assert.equal(app.notices.length, 1, address);
    assert.equal(app.notices[0].level, "error", address);
  }
  // A local launch returns a bare id; a prefixed one belongs to another machine.
  const app = mount({ active: LOCAL, hc: async () => receipt("yun-pc/t4") });
  app.click("coordinator-start");
  await app.settle();
  same(app.runs, []);
  assert.equal(app.notices[0].level, "error");
});

test("Coordinator control captures the Space in the click, before the spawned task runs", async () => {
  const calls = [];
  const app = mount({ active: LOCAL, hc: async (args) => { calls.push(args); return receipt("t9"); } });
  // The host queues the task: the Space changes before the task body starts.
  let start;
  const queued = { stop_propagation() {}, spawn: (task) => { start = () => task(queued); return Promise.resolve(); } };
  app.registry.get("coordinator-start").calls.find((call) => call.method === "on_click").args[0]({}, queued);
  app.switchTo(REMOTE);
  start();
  await app.settle();
  same(calls, [["run", "--json", "--bg", "--no-parent", "--cwd", LOCAL.folder, "coordinator", PROMPT]], "the launch uses the Space that was active at the click");
  same(app.runs, [], "the active Space is no longer the captured one, so nothing is attached");
  assert.equal(app.notices[0]?.level, "info");
});

test("Coordinator control does nothing when no Space is active", async () => {
  const calls = [];
  const app = mount({ active: { id: "space-gone", machine: null, folder: "/x", active: false, tabs: [] }, hc: async (args) => { calls.push(args); return receipt("t9"); } });
  app.click("coordinator-start");
  await app.settle();
  same(calls, [], "hc is not called");
  same(app.runs, [], "nothing is attached");
  assert.equal(app.notices.length, 1);
  assert.equal(app.notices[0].level, "error");
});

test("Coordinator control defers the keep when the Space is gone after a valid click", async () => {
  let answer;
  const app = mount({ active: LOCAL, hc: () => new Promise((r) => { answer = r; }) });
  app.click("coordinator-start");
  await new Promise((r) => setImmediate(r));
  app.switchTo({ id: "space-gone", machine: null, folder: "/x", active: false, tabs: [] });
  answer(receipt("t9"));
  await app.settle();
  same(app.runs, [], "no keep without an active Space");
  assert.equal(app.notices[0]?.level, "info");
  same(app.notices[0].action, { name: "terminal.keep", args: { terminal: "t9" } });
});

test("Coordinator control tells a remote launch to return to its Space before using the keep action", async () => {
  let answer;
  const app = mount({ active: REMOTE, hc: () => new Promise((r) => { answer = r; }) });
  app.click("coordinator-start");
  await new Promise((r) => setImmediate(r));
  app.switchTo(LOCAL);
  answer(receipt("yun-pc/t4"));
  await app.settle();
  same(app.runs, []);
  const notice = app.notices[0];
  assert.equal(notice.level, "info");
  same(notice.action, { name: "terminal.keep", args: { terminal: "yun-pc/t4" } });
  assert.match(notice.body, /yun-pc/, "the notice names the machine");
  assert.match(notice.body, /回到|返回/, "the notice says to return to the original Space first");
});

test("Coordinator control attaches the returned address even when the first message was not sent", async () => {
  const calls = [];
  const app = mount({ active: LOCAL, hc: async (args) => { calls.push(args); return receipt("t9", false); } });
  app.click("coordinator-start");
  await app.settle();
  same(keepCalls(app.runs), [["terminal.keep", { terminal: "t9" }]]);
  assert.equal(calls.length, 1, "no follow-up hc call");
  same(app.notices, []);
});

test("Coordinator control reports a failed launch and changes nothing", async () => {
  const failures = [
    ["hc rejected", () => Promise.reject(new Error("machine unreachable"))],
    ["nonzero code", async () => ({ code: 1, stdout: "", stderr: "no such template" })],
    ["malformed JSON", async () => ({ code: 0, stdout: "{not json", stderr: "" })],
    ["JSON that is not an object", async () => ({ code: 0, stdout: "[]", stderr: "" })],
    ["missing address", async () => receipt(undefined)],
    ["empty address", async () => receipt("")],
    ["address that is not text", async () => receipt(42)],
    ["address with a space", async () => receipt("t9 --on box")],
  ];
  for (const [name, hc] of failures) {
    const app = mount({ active: LOCAL, hc });
    app.click("coordinator-start");
    await app.settle();
    same(app.runs, [], name);
    assert.equal(app.notices.length, 1, name);
    assert.equal(app.notices[0].level, "error", name);
    assert.equal(app.notices[0].action, undefined, `${name}: no keep action`);
  }
});

test("+ still opens the new-menu and the Coordinator control opens no overlay", async () => {
  const overlays = [];
  const calls = [];
  const app = mount({ active: LOCAL, hc: async (args) => { calls.push(args); return receipt("t9"); } });
  // The harness records `openOverlay` only when the test supplies it.
  const registry = new Map();
  const Tabs = runInNewContext(`${source}\nTabs;`, {
    View: class {},
    div: () => element("div", registry),
    h_flex: () => element("h_flex", registry),
    svg: () => element("svg", registry),
    image: () => element("image", registry),
    spaces: () => [LOCAL],
    panes: () => [],
    run() {},
    openOverlay: (...args) => overlays.push(args),
    hc: async (args) => { calls.push(args); return receipt("t9"); },
    notify() {},
    theme: () => ({
      dim: "dim", hover: "hover", foreground: "foreground", chrome: "chrome",
      border: "border", muted: "muted", selected: "selected", raised: "raised",
    }),
    window: () => ({ platform: "macos", titlebar: "native", fullscreen: false, buttons: false }),
    layout: () => ({ id: "root", children: [] }),
    settings: () => ({ zoom: 1 }),
  });
  const view = new Tabs();
  Object.assign(view, {
    pressed: null,
    scroll: { scroll_to_item() {} },
    panels: {},
    swipe: { acc: 0, steps: 0, at: 0, last: 0 },
  });
  view.render();
  assert.equal(overlays.length, 0, "rendering opens no overlay");
  const click = (id) => registry.get(id).calls.find((call) => call.method === "on_click").args[0]({}, { stop_propagation() {} });
  click("tab-new");
  assert.equal(overlays.length, 1, "+ opens the new-menu");
  assert.equal(overlays[0][0].mod, "new-menu");
  same(calls, [], "+ does not call hc");
  assert.ok(registry.has("coordinator-start"));
  assert.ok(app.registry.has("tab-new") && app.registry.has("coordinator-start"));
});
