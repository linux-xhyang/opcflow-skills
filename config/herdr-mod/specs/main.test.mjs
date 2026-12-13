import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { activeTarget, responseIsCurrent } from "./model.js";

const source = readFileSync(new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "")
  .replace("export default class Specs", "class Specs");

const spec = (directory = "req-a", active = true) => ({
  directory, name: `需求 ${directory}`, branch: "feature/x", active,
  created_at: "2026-12-11T09:00:00Z", updated_at: "2026-12-11T09:00:00Z",
  path: `/work/.herdr/specs/${directory}`, index_path: `/work/.herdr/specs/${directory}/index.html`,
});

function listResponse(root = "/work") {
  return { schema_version: 1, op: "list", workspace: "/work", root, git_branch: "feature/x",
    active: "req-a", specs: [spec()] };
}

const targetFor = (workspace, machine = null, id = "local") => Object.freeze({
  key: JSON.stringify([id, machine, workspace ?? ""]),
  space: id, name: "Local", machine, workspace,
});

function controllerFixture(handler, { immediate = false } = {}) {
  let spaceList = [{ id: "local", name: "Local", active: true, machine: null, folder: "/stale",
    tabs: [{ id: "tab1", active: true }] }];
  let paneList = [{ pane: "p1", tab: "tab1", cwd: "/work" }];
  let focus = null;
  const calls = [];
  const traces = new Map();
  const runs = [];
  const opened = [];
  const element = (kind) => {
    const state = { kind, calls: [], childNodes: [] };
    let proxy;
    proxy = new Proxy(state, {
      get(target, property) {
        if (property in target) return target[property];
        return (...args) => {
          target.calls.push({ method: property, args });
          if (property === "id") traces.set(args[0], proxy);
          if (property === "child") target.childNodes.push(args[0]);
          if (property === "children") target.childNodes.push(...args[0]);
          if (property === "when" && args[0]) args[1](proxy);
          return proxy;
        };
      },
    });
    return proxy;
  };
  const InputState = {
    new({ value = "" } = {}) {
      let current = value;
      const handlers = new Map();
      return {
        value: () => current,
        set_value: (next) => { current = next; },
        on: (event, handler) => handlers.set(event, handler),
        focus() {},
        emitChange: (next, cx) => { current = next; handlers.get("change")?.({}, cx); },
      };
    },
  };
  const uiGlobals = {
    div: () => element("div"), h_flex: () => element("h_flex"), v_flex: () => element("v_flex"),
    Input: { new: (state) => { const node = element("input"); node.state = state; return node; } },
    InputState,
  };
  const Specs = runInNewContext(`${source}\nSpecs;`, {
    View: class {}, ...uiGlobals,
    createBackend: () => ({}), activeTarget, responseIsCurrent,
    checking: () => false, notify() {},
    spaces: () => spaceList, panes: () => paneList, focused: () => focus,
    exec: async (command, argv, options) => { opened.push({ command, argv, options }); return { code: 0, stdout: "", stderr: "" }; },
    window: () => ({ platform: "macos" }),
    theme: () => ({
      border: "border", dim: "dim", foreground: "fg", muted: "muted", selected: "selected",
      raised: "raised", solid: "solid", solid_foreground: "solid-fg", surface: "surface",
      chrome: "chrome", hover: "hover", ansi1: "red", ansi2: "green", accent: "accent",
      input: "input", background: "bg", popover: "popover",
    }),
  });

  const queued = [];
  const running = [];
  const cx = {
    notify() {},
    focus_handle() { return { focus() {} }; },
    stop_propagation() {},
    timer: { after(_ms, _fn) {} },
    spawn(fn) {
      if (immediate) running.push(Promise.resolve().then(() => fn(cx)));
      else queued.push(() => fn(cx));
    },
  };

  const view = new Specs();
  Object.assign(view, {
    backend: { request: async (selected, request) => {
      calls.push({ target: { ...selected }, request: structuredClone(request) });
      return handler(selected, request);
    } },
    target: activeTarget(spaceList, paneList, focus),
    data: null, trash: null, showTrash: false,
    loading: false, error: null, notice: null, generation: 0, pendingDelete: null,
    editor: null, editorKey: null,
  });

  async function drain() {
    while (queued.length) await queued.shift()();
    while (running.length) await running.shift();
  }
  return {
    view, cx, calls, drain, traces, runs, opened,
    setSpaces(next) { spaceList = next; },
    setPanes(next) { paneList = next; },
    setFocus(next) { focus = next; },
    setWorkspace(cwd, machine = null) {
      spaceList = [{ id: "local", name: "Local", active: true, machine, folder: "/stale",
        tabs: [{ id: "tab1", active: true }] }];
      paneList = [{ pane: "p1", tab: "tab1", cwd }];
      focus = null;
    },
  };
}

function clickTrace(trace, cx) {
  const call = trace.calls.find((candidate) => candidate.method === "on_click");
  assert(call, "control must have an on_click callback");
  call.args[0]({}, cx);
}

test("rendered New and Edit clicks repaint the editor without another refresh", () => {
  for (const mode of ["create", "edit"]) {
    const fixture = controllerFixture(() => { throw new Error("opening editor must not request backend"); });
    fixture.view.data = listResponse();
    let dirty = false;
    fixture.cx.notify = () => { dirty = true; };
    let painted = fixture.view.render(fixture.cx);
    const rootId = () => painted.calls.find((call) => call.method === "id")?.args[0];
    assert.equal(rootId(), "specs");
    dirty = false;
    const button = fixture.traces.get(mode === "create" ? "specs-add" : "spec-edit-req-a");
    clickTrace(button, fixture.cx);
    if (dirty) painted = fixture.view.render(fixture.cx);
    assert.equal(rootId(), "spec-editor", `${mode} click must repaint without manual refresh`);
    assert.equal(fixture.view.editor.mode, mode);
    assert.equal(fixture.calls.length, 0);
  }
});

test("load populates specs and ignores a stale response after a cwd change", async () => {
  const fixture = controllerFixture((selected, request) => {
    if (request.op === "list") return listResponse(selected.workspace);
    throw new Error(`unexpected ${request.op}`);
  });
  fixture.view.load(fixture.cx);
  await fixture.drain();
  assert.equal(fixture.view.data.specs.length, 1);
  assert.equal(fixture.view.data.active, "req-a");

  fixture.setWorkspace("/remote", "host");
  fixture.view.load(fixture.cx);
  await fixture.drain();
  assert.equal(fixture.view.target.machine, "host");
});

test("remote Space is refused without issuing any request", async () => {
  const fixture = controllerFixture(() => { throw new Error("must not call"); });
  fixture.setWorkspace("/remote", "host");
  fixture.view.load(fixture.cx);
  await fixture.drain();
  assert.match(fixture.view.error, /仅支持本机 Space/);
  assert.equal(fixture.calls.length, 0);
});

test("manager renders spec rows and the empty state", () => {
  const fixture = controllerFixture(() => listResponse());
  fixture.view.data = listResponse();
  fixture.view.target = targetFor("/work");
  fixture.view.render(fixture.cx);
  assert(fixture.traces.has("spec-req-a"), "active spec row should render");
  assert(fixture.traces.has("spec-activate-req-a") === false);
  assert(fixture.traces.has("spec-clear-req-a"), "active spec shows clear action");
  assert(fixture.traces.has("specs-add"), "create button exists");
  assert(fixture.traces.has("specs-trash"), "trash toggle exists");

  fixture.view.data = { ...listResponse(), specs: [], root: null };
  fixture.view.render(fixture.cx);
  assert(fixture.traces.has("specs-add"), "empty state still shows create entry");
});

test("create editor issues op create using the CLI cwd", async () => {
  const fixture = controllerFixture((_selected, request) => {
    if (request.op === "create") return { schema_version: 1, op: "create", root: "/work", active: "req-a", spec: spec() };
    if (request.op === "list") return { ...listResponse(), root: "/work", specs: [], active: null };
    throw new Error(`unexpected ${request.op}`);
  });
  fixture.view.data = { ...listResponse(), root: "/work", specs: [], active: null };
  fixture.view.openEditor("create", null);
  fixture.view.name.set_value("新需求");
  fixture.view.directory.set_value("new-req");
  fixture.view.saveEditor(fixture.cx);
  await fixture.drain();
  const create = fixture.calls.find((call) => call.request.op === "create");
  assert(create, "create request issued");
  assert.equal(create.request.name, "新需求");
  assert.equal(create.request.directory, "new-req");
  assert.equal(create.request.active, true);
  assert.equal(create.request.root, undefined, "no separate root field is sent");
});

test("activate and clear issue activate ops with directory and null", async () => {
  const ops = [];
  const fixture = controllerFixture((_selected, request) => {
    ops.push(request);
    return { schema_version: 1, op: request.op, active: request.directory ?? null,
      spec: spec(), deleted: "x", directory: request.directory ?? "x" };
  });
  const target = fixture.view.target;
  fixture.view.data = listResponse();
  fixture.view.activate("req-a", target, fixture.cx);
  await fixture.drain();
  fixture.view.clearActive(target, fixture.cx);
  await fixture.drain();
  assert.deepEqual(ops.filter((op) => op.op === "activate").map((op) => [op.op, op.directory]),
    [["activate", "req-a"], ["activate", null]]);
});

test("delete requires a two-step confirm before issuing op delete", async () => {
  const ops = [];
  const fixture = controllerFixture((_selected, request) => {
    ops.push(request.op);
    return { schema_version: 1, op: request.op, deleted: "req-a", active: null };
  });
  const target = fixture.view.target;
  fixture.view.data = listResponse();
  fixture.view.requestDelete("req-a", target, fixture.cx);
  assert.equal(fixture.view.pendingDelete.directory, "req-a");
  assert.equal(fixture.view.pendingDelete.op, "delete");
  assert.equal(ops.length, 0, "first click only arms");
  fixture.view.requestDelete("req-a", target, fixture.cx);
  await fixture.drain();
  assert.equal(ops[0], "delete");
});

test("open index and directory use the platform opener without shell interpolation", async () => {
  const fixture = controllerFixture(() => listResponse());
  fixture.view.target = targetFor("/work");
  fixture.view.openPath("/work/.herdr/specs/req-a/index.html", fixture.view.target, fixture.cx);
  await fixture.drain();
  assert.equal(fixture.opened.length, 1);
  assert.equal(fixture.opened[0].command, "open");
  assert.deepEqual(Array.from(fixture.opened[0].argv), ["/work/.herdr/specs/req-a/index.html"]);
  assert.equal(fixture.opened[0].options.on, null);
});

test("a stale editor is rejected instead of updating the newly focused project", async () => {
  const ops = [];
  const fixture = controllerFixture((_selected, request) => {
    ops.push(request.op);
    if (request.op === "list") return listResponse("/work");
    if (request.op === "update") return { schema_version: 1, op: "update", active: null, spec: spec() };
    throw new Error(`unexpected ${request.op}`);
  });
  fixture.view.data = listResponse("/work");
  fixture.view.target = targetFor("/work");
  fixture.view.openEditor("edit", spec("req-a"));
  fixture.setWorkspace("/other");
  fixture.view.name.set_value("改名");
  fixture.view.saveEditor(fixture.cx);
  await fixture.drain();
  assert.match(fixture.view.error, /项目已切换/);
  assert.equal(ops.length, 0, "no mutation should be issued from a stale editor");
});

test("loadTrash surfaces backend errors instead of silently emptying the list", async () => {
  const fixture = controllerFixture((_selected, request) => {
    if (request.op === "trash") throw new Error("backend down");
    throw new Error(`unexpected ${request.op}`);
  });
  fixture.view.target = targetFor("/work");
  fixture.view.loadTrash(fixture.cx);
  await fixture.drain();
  assert.match(fixture.view.error, /backend down/);
  assert.equal(fixture.view.trash, null);
});

test("loadTrash ignores a stale response after the generation advances", async () => {
  let release;
  const pending = new Promise((resolve) => { release = resolve; });
  const fixture = controllerFixture((_selected, request) => {
    if (request.op === "trash") return pending;
    throw new Error(`unexpected ${request.op}`);
  }, { immediate: true });
  fixture.view.target = targetFor("/work");
  fixture.view.loadTrash(fixture.cx);
  await Promise.resolve();
  fixture.view.generation++;
  release({ schema_version: 1, op: "trash", root: "/work",
    items: [{ directory: "a", name: "A", branch: null }] });
  await fixture.drain();
  assert.equal(fixture.view.trash, null, "stale trash response must not overwrite newer state");
});

test("armed delete confirmation is reset when the project changes", async () => {
  const ops = [];
  const fixture = controllerFixture((selected, request) => {
    if (request.op === "list") return listResponse(selected.workspace);
    ops.push(request.op);
    return { schema_version: 1, op: request.op, deleted: "req-a", active: null };
  });
  fixture.setWorkspace("/proj-a");
  fixture.view.render(fixture.cx);
  await fixture.drain();
  fixture.view.requestDelete("req-a", fixture.view.target, fixture.cx);
  assert.equal(fixture.view.pendingDelete.op, "delete");
  assert.equal(fixture.view.pendingDelete.key, fixture.view.target.key);

  fixture.setWorkspace("/proj-b");
  fixture.view.render(fixture.cx);
  await fixture.drain();
  assert.equal(fixture.view.pendingDelete, null, "confirmation reset on project transition");

  fixture.view.requestDelete("req-a", fixture.view.target, fixture.cx);
  assert.equal(fixture.view.pendingDelete.op, "delete");
  assert.equal(fixture.view.pendingDelete.key, fixture.view.target.key);
  assert.equal(ops.length, 0, "first click in the new project only arms");
});

test("a stale row handler targets its origin project after a reload", async () => {
  const fixture = controllerFixture((selected, request) => {
    if (request.op === "list") return listResponse(selected.workspace);
    return { schema_version: 1, op: request.op, active: null, spec: spec(), deleted: "x",
      directory: request.directory ?? "x" };
  });
  fixture.setWorkspace("/proj-a");
  fixture.view.render(fixture.cx);
  await fixture.drain();
  fixture.view.render(fixture.cx);
  const stale = fixture.traces.get("spec-index-req-a");
  assert(stale, "A row index action rendered");

  fixture.setWorkspace("/proj-b");
  fixture.view.render(fixture.cx);
  await fixture.drain();

  clickTrace(stale, fixture.cx);
  await fixture.drain();
  const index = fixture.calls.find((call) => call.request.op === "index");
  assert(index, "index request issued");
  assert.equal(index.target.workspace, "/proj-a", "stale handler must address its origin project");
});

test("switching CLI cwd changes the new context without redirecting an existing editor", async () => {
  const fixture = controllerFixture((selected, request) => {
    if (request.op === "list") return listResponse(selected.workspace);
    return { schema_version: 1, op: request.op, active: null, spec: spec(), deleted: "x",
      directory: request.directory ?? "x" };
  });
  fixture.setWorkspace("/proj-a");
  fixture.view.render(fixture.cx);
  await fixture.drain();
  fixture.view.openEditor("edit", spec("req-a"));
  // Focus A -> B -> A with no intermediate render: save still targets A.
  fixture.setWorkspace("/proj-b");
  fixture.setWorkspace("/proj-a");
  fixture.view.name.set_value("改名");
  fixture.view.saveEditor(fixture.cx);
  await fixture.drain();
  const update = fixture.calls.find((call) => call.request.op === "update");
  assert.equal(update.target.workspace, "/proj-a", "A->B->A editor still targets A");
});
