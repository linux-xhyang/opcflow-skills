import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { createBackend, validateResponse, validateCatalogResponse } from "./backend.js";
import { ROLES, activeTarget, changesFromDraft, responseIsCurrent } from "./model.js";

const target = (path = "/work/.herdr/agents_role.toml") => ({
  path, canonical_path: path, symlink: null, exists: true,
  device: 1, inode: 2, digest: "sha256:abc",
});
const configured = () => ({ agent: { kind: "inherit" }, model: { kind: "inherit" } });
function response(scope = "project", revisionName = "r1", workspace = "/work") {
  const file = target(scope === "project" ? `${workspace}/.herdr/agents_role.toml` : "/home/u/.config/opcflow/agents_role.toml");
  return {
    schema_version: 1,
    scope,
    workspace,
    agents: ["codex", "claude"],
    roles: ROLES.map((role) => ({
      role, agent: "codex", model: "default-model", upper_agent: "codex", upper_model: "default-model",
      agent_source: "global-default", model_source: "agent-default",
      configured: configured(),
    })),
    target: file,
    revision: { scope, target: { ...file, digest: `sha256:${revisionName}` }, dependencies: [] },
  };
}

test("backend routes a literal argv request to the captured Space machine", async () => {
  const calls = [];
  const backend = createBackend(async (...args) => {
    calls.push(args);
    return { code: 0, stdout: JSON.stringify(response("project", "r1", "/srv/source")), stderr: "" };
  });
  const selected = { machine: "build-host", workspace: "/srv/source" };
  await backend.request(selected, {
    op: "preview", scope: "project",
    changes: { developer: { model: { kind: "set", value: "$(touch never); `id`" } } },
  });
  assert.equal(calls.length, 1);
  const [command, argv, options] = calls[0];
  assert.equal(command, "opc-agent-model");
  assert.deepEqual(argv.slice(0, 2), ["config-json", "--request"]);
  assert.equal(options.on, "build-host");
  const payload = JSON.parse(argv[2]);
  assert.equal(payload.workspace, "/srv/source");
  assert.equal(payload.changes.developer.model.value, "$(touch never); `id`");
});

test("catalog uses a separate literal read-only request", async () => {
  const calls = [];
  const catalog = { schema_version: 1, op: "models", agent: "codex", status: "unavailable",
    source: "Unsupported custom command", freshness: null, complete: false,
    message: "use Custom", models: [] };
  const backend = createBackend(async (...args) => {
    calls.push(args); return { code: 0, stdout: JSON.stringify(catalog), stderr: "" };
  });
  await backend.catalog({ machine: "remote", workspace: "/work" }, "codex");
  assert.equal(calls[0][0], "opc-agent-model");
  assert.equal(calls[0][2].on, "remote");
  assert.equal(calls[0][2].timeout, 10000);
  const payload = JSON.parse(calls[0][1][2]);
  assert.deepEqual(payload, { op: "models", agent: "codex", workspace: "/work" });
});

test("missing remote deployment reports the target entry point", async () => {
  const backend = createBackend(async () => ({ code: 127, stdout: "", stderr: "opc-agent-model: not found" }));
  await assert.rejects(
    backend.request({ machine: "remote", workspace: "/work" }, { op: "read", scope: "project" }),
    /目标机器角色配置入口不可用.*not found/,
  );
});

test("malformed, duplicate and missing role fields are rejected before rendering", () => {
  const malformed = [
    { ...response(), roles: [] },
    { ...response(), roles: response().roles.map((row, index) => index === 6 ? { ...row, role: "developer" } : row) },
    { ...response(), roles: response().roles.map((row) => row.role === "tester" ? { ...row, configured: undefined } : row) },
    { ...response(), roles: response().roles.map((row) => row.role === "tester" ? { ...row, model_source: undefined } : row) },
  ];
  for (const value of malformed) assert.throws(() => validateResponse(value), /响应不兼容/);
  assert.equal(validateResponse(response()).roles.length, 7);
});

test("Space identity and stale generation protect responses", () => {
  const local = activeTarget([{ id: "s", active: true, machine: null, folder: "/work", name: "P" }]);
  const remote = activeTarget([{ id: "s", active: true, machine: "remote", folder: "/work", name: "P" }]);
  assert.notEqual(local.key, remote.key);
  assert.equal(responseIsCurrent(local, remote, 3, 3), false);
  assert.equal(responseIsCurrent(local, local, 2, 3), false);
  assert.equal(responseIsCurrent(remote, remote, 3, 3), true);
});

test("active target prefers a live Space pane cwd over a stale Space folder", () => {
  const spaces = [{ id: "s", active: true, machine: null, folder: "/stale", name: "P",
    tabs: [{ id: "tab1", active: true }, { id: "tab2" }] }];
  const panes = [
    { pane: "p2", tab: "tab2", cwd: "/repo/b" },
    { pane: "p1", tab: "tab1", cwd: "/repo/a" },
  ];
  assert.equal(activeTarget(spaces, panes, { space: "s", pane: "p2", cwd: "/repo/b" }).workspace, "/repo/b");
  assert.equal(activeTarget(spaces, panes, null).workspace, "/repo/a");
  assert.equal(activeTarget(spaces, [], null).workspace, "/stale");
});

test("catalog response validation is separate and rejects unsafe selectors", () => {
  const valid = { schema_version: 1, op: "models", agent: "codex", status: "cached",
    source: "Codex account cache", freshness: "now", complete: false, message: "partial",
    models: [{ value: "model", label: "Model", selectable: true, kind: "model" }] };
  assert.equal(validateCatalogResponse(valid, "codex"), valid);
  assert.throws(() => validateCatalogResponse({ ...valid, agent: "claude" }, "codex"), /catalog/);
  assert.throws(() => validateCatalogResponse({ ...valid, models: [{ ...valid.models[0], value: null }] }, "codex"), /selector/);
});

test("draft emits inherit, native default and explicit model distinctly", () => {
  const rows = [{ role: "developer", configured: configured() }];
  const model = { value: () => "sonnet" };
  const drafts = new Map([["developer", { agentKind: "set", agent: "claude", modelKind: "set", model }]]);
  assert.deepEqual(changesFromDraft(rows, drafts), {
    developer: {
      agent: { kind: "set", value: "claude" },
      model: { kind: "set", value: "sonnet" },
    },
  });
  drafts.get("developer").modelKind = "native";
  assert.deepEqual(changesFromDraft(rows, drafts).developer.model, { kind: "native" });
  drafts.get("developer").agentKind = "inherit";
  assert.equal(changesFromDraft(rows, drafts).developer.agent, undefined);
});

const source = readFileSync(new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "")
  .replace("export default class FlowRoles", "class FlowRoles");
const dropdownSource = readFileSync(new URL("./dropdown.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "")
  .replaceAll("export function ", "function ");

function controllerFixture(handler, { immediate = false } = {}) {
  let spaceList = [{ id: "local", name: "Local", active: true, machine: null, folder: "/work" }];
  let paneList = [];
  let focus = null;
  const calls = [];
  const renderProps = [];
  const traces = new Map();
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
        on: (event, handler) => { handlers.set(event, handler); },
        emitChange: (next, cx) => {
          current = next;
          handlers.get("change")?.({}, cx);
        },
      };
    },
  };
  const uiGlobals = {
    div: () => element("div"), h_flex: () => element("h_flex"), v_flex: () => element("v_flex"),
    Select: { new: (id) => { const node = element("select"); traces.set(id, node); return node; } },
    Popup: { new: () => element("popup") },
    ScrollHandle: { new: () => {
      const calls = [];
      return { calls, scroll_to_item: (index) => { calls.push({ method: "scroll_to_item", args: [index] }); } };
    } },
  };
  const dropdown = runInNewContext(`${dropdownSource}\n({createDropdown, renderDropdown, selectableIndex});`, uiGlobals);
  const { createDropdown, renderDropdown } = dropdown;
  const captureRenderDropdown = (props) => { renderProps.push(props); return renderDropdown(props); };
  const FlowRoles = runInNewContext(`${source}\nFlowRoles;`, {
    View: class {}, InputState, Input: { new: () => element("input") }, ...uiGlobals,
    createBackend, createDropdown, renderDropdown: captureRenderDropdown, ROLES, activeTarget, changesFromDraft,
    responseIsCurrent, spaces: () => spaceList, panes: () => paneList, focused: () => focus, notify() {},
    theme: () => ({
      border: "border", dim: "dim", foreground: "fg", selected: "selected", raised: "raised",
      solid: "solid", solid_foreground: "solid-fg", surface: "surface", ansi1: "red", ansi2: "green",
    }),
  });
  const focusCx = { notify() {}, focus_handle: () => ({ focusCalls: 0, focus() { this.focusCalls++; } }) };
  const view = new FlowRoles();
  Object.assign(view, {
    backend: { request: async (selected, request) => {
      calls.push({ target: { ...selected }, request: structuredClone(request) });
      return handler(selected, request);
    } },
    scope: "project", target: activeTarget(spaceList),
    data: response(), baseData: response(), drafts: new Map(),
    loading: false, saving: false, error: null, notice: null,
    generation: 1, draftVersion: 0, previewVersion: 0,
    saveRevision: response().revision, catalogs: new Map(), catalogPending: new Map(),
    scopeSelect: createDropdown(focusCx),
  });
  view.resetDrafts(focusCx);
  const queued = [];
  const running = [];
  const cx = {
    notify() {},
    focus_handle() { return { focusCalls: 0, focus() { this.focusCalls++; } }; },
    stop_propagation() {},
    spawn(fn) {
      if (immediate) running.push(Promise.resolve().then(() => fn(cx)));
      else queued.push(() => fn(cx));
    },
  };
  async function drain() {
    while (queued.length) await queued.shift()();
    while (running.length) await running.shift();
  }
  return {
    view, cx, calls, drain, traces, dropdown, renderProps,
    setSpaces(next) { spaceList = next; },
    setPanes(next) { paneList = next; },
    setFocus(next) { focus = next; },
  };
}

function editDeveloper(view) {
  const draft = view.drafts.get("developer");
  draft.agentKind = "set";
  draft.agent = "claude";
  view.draftVersion++;
  view.previewVersion = -1;
}

function developerAgentResponse(revision, kind) {
  const data = response("project", revision);
  const row = data.roles.find((candidate) => candidate.role === "developer");
  if (kind === "set") {
    row.agent = "claude";
    row.configured.agent = { kind: "set", value: "claude" };
  }
  return data;
}

function renderDeveloper(fixture) {
  fixture.view.roleRow(fixture.view.data.roles.find((row) => row.role === "developer"), {
    border: "border", dim: "dim", foreground: "fg", selected: "selected", raised: "raised",
    solid: "solid", solid_foreground: "solid-fg",
  });
}

function clickTrace(trace, cx) {
  const call = trace.calls.find((candidate) => candidate.method === "on_click");
  assert(call, "rendered control must have an on_click callback");
  call.args[0]({}, cx);
}

test("controller exercises preview then save with preview revision", async () => {
  const fixture = controllerFixture((_target, request) => {
    if (request.op === "preview") return response("project", "preview");
    if (request.op === "save") return response("project", "saved");
    throw new Error(`unexpected ${request.op}`);
  });
  editDeveloper(fixture.view);
  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  assert.equal(fixture.view.previewVersion, fixture.view.draftVersion);
  fixture.view.save(fixture.cx);
  await fixture.drain();
  assert.deepEqual(fixture.calls.map((call) => call.request.op), ["preview", "save"]);
  assert.equal(fixture.calls[0].request.scope, "project");
  assert.equal(fixture.calls[1].request.scope, "project");
  assert.equal(fixture.calls[1].request.revision.target.digest, "sha256:preview");
  assert.equal(fixture.view.saving, false);
  assert.equal(fixture.view.data.revision.target.digest, "sha256:saved");
});

test("save without a prior preview runs preview then save", async () => {
  const ops = [];
  const fixture = controllerFixture((_target, request) => {
    ops.push(request.op);
    if (request.op === "preview") return response("project", "preview");
    if (request.op === "save") return response("project", "saved");
    throw new Error(`unexpected ${request.op}`);
  });
  editDeveloper(fixture.view);
  fixture.view.render(fixture.cx);
  const saveButton = fixture.traces.get("roles-save");
  assert(saveButton.calls.some((call) => call.method === "disabled" && call.args[0] === false),
    "dirty save must be enabled before preview");
  fixture.view.save(fixture.cx);
  await fixture.drain();
  assert.deepEqual(ops, ["preview", "save"]);
  assert.equal(fixture.view.saving, false);
  assert.equal(fixture.view.data.revision.target.digest, "sha256:saved");
});

test("queued save retains captured project scope while scope transition clears state", async () => {
  const fixture = controllerFixture((_target, request) => {
    if (request.op === "preview" || request.op === "save") return response("project", request.op);
    if (request.op === "read") return response("global", "global-read");
    throw new Error(`unexpected ${request.op}`);
  });
  editDeveloper(fixture.view);
  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  fixture.view.save(fixture.cx);
  fixture.view.setScope("global", fixture.cx);
  assert.equal(fixture.view.saving, false);
  assert.equal(fixture.view.baseData, null);
  await fixture.drain();
  const save = fixture.calls.find((call) => call.request.op === "save");
  assert.equal(save.request.scope, "project");
  assert.equal(save.target.workspace, "/work");
  assert.equal(fixture.view.scope, "global");
  assert.equal(fixture.view.data.scope, "global");
  assert.equal(fixture.view.saving, false);
});

test("project target follows live pane cwd instead of the stale Space folder", async () => {
  const fixture = controllerFixture((selected, request) => {
    if (request.op === "read") return response("project", "live-read", selected.workspace);
    throw new Error(`unexpected ${request.op}`);
  });
  fixture.setSpaces([{ id: "local", name: "Local", active: true, machine: null, folder: "/stale",
    tabs: [{ id: "tab1", active: true }] }]);
  fixture.setPanes([{ pane: "p1", tab: "tab1", cwd: "/live/repo" }]);
  fixture.view.syncTarget(fixture.cx);
  await fixture.drain();
  assert.equal(fixture.view.target.workspace, "/live/repo");
  assert.equal(fixture.calls[0].target.workspace, "/live/repo");
  assert.equal(fixture.view.data.workspace, "/live/repo");
});

test("refresh after conflict rebases partial inherit/native intents and requires re-preview", async () => {
  let previewCount = 0;
  let saveCount = 0;
  const fresh = response("project", "fresh");
  fresh.roles.find((row) => row.role === "reviewer").configured.model = { kind: "set", value: "disk-model" };
  const fixture = controllerFixture((_target, request) => {
    if (request.op === "preview") {
      previewCount++;
      return response("project", previewCount === 1 ? "preview-1" : "preview-2");
    }
    if (request.op === "save") {
      saveCount++;
      if (saveCount === 1) throw new Error("configuration conflict: refresh");
      return response("project", "saved-after-refresh");
    }
    if (request.op === "read") return fresh;
    throw new Error(`unexpected ${request.op}`);
  });
  const oldReviewer = fixture.view.baseData.roles.find((row) => row.role === "reviewer");
  oldReviewer.configured.model = { kind: "set", value: "old-model" };
  fixture.view.data.roles.find((row) => row.role === "reviewer").configured.model = { kind: "set", value: "old-model" };
  fixture.view.resetDrafts(fixture.cx);
  fixture.view.drafts.get("developer").modelKind = "native";
  fixture.view.drafts.get("reviewer").modelKind = "inherit";
  fixture.view.draftVersion = 1;
  fixture.view.previewVersion = -1;

  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  fixture.view.save(fixture.cx);
  await fixture.drain();
  assert.match(fixture.view.error, /configuration conflict/);
  assert.equal(fixture.view.drafts.get("developer").modelKind, "native");
  assert.equal(fixture.view.drafts.get("reviewer").modelKind, "inherit");

  fixture.view.refresh(fixture.cx);
  await fixture.drain();
  assert.equal(fixture.view.baseData.revision.target.digest, "sha256:fresh");
  assert.equal(fixture.view.drafts.get("developer").modelKind, "native");
  assert.equal(fixture.view.drafts.get("reviewer").modelKind, "inherit");
  assert.equal(fixture.view.previewVersion, -1);
  const rebased = changesFromDraft(fixture.view.baseData.roles, fixture.view.drafts);
  assert.deepEqual(rebased.developer.model, { kind: "native" });
  assert.deepEqual(rebased.reviewer.model, { kind: "inherit" });

  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  fixture.view.save(fixture.cx);
  await fixture.drain();
  assert.equal(previewCount, 2);
  assert.equal(saveCount, 2);
  assert.equal(fixture.view.data.revision.target.digest, "sha256:saved-after-refresh");
  const secondPreview = fixture.calls.filter((call) => call.request.op === "preview")[1];
  assert.deepEqual(secondPreview.request.changes.developer.model, { kind: "native" });
  assert.deepEqual(secondPreview.request.changes.reviewer.model, { kind: "inherit" });
});

test("native dropdown rendering is bounded and keeps header/footer actions", () => {
  const fixture = controllerFixture(() => response());
  fixture.view.data.agents = Array.from({ length: 24 }, (_, index) => `agent-${index}-${"x".repeat(56)}`);
  renderDeveloper(fixture);
  for (const id of ["role-developer-agent", "role-developer-model"]) {
    const list = fixture.traces.get(`${id}-list`);
    assert(list);
    const scrollChild = fixture.traces.get(`${id}-scroll`);
    assert(scrollChild);
    assert(scrollChild.calls.some((call) => call.method === "overflow_y_scrollbar"));
    assert(scrollChild.calls.some((call) => call.method === "track_scroll"));
    const wheel = list.calls.find((call) => call.method === "on_scroll_wheel");
    assert(wheel, `${id}-list must register an on_scroll_wheel handler`);
    let stopped = false;
    wheel.args[0]({}, { stop_propagation() { stopped = true; } });
    assert.equal(stopped, true, `${id}-list wheel handler must stop propagation`);
  }
  fixture.view.target = { ...fixture.view.target, workspace: `/${"very-long/".repeat(30)}` };
  fixture.view.render(fixture.cx);
  const headerTarget = fixture.traces.get("roles-target");
  const footerStatus = fixture.traces.get("roles-footer-status");
  assert(headerTarget.calls.some((call) => call.method === "flex_1"));
  assert(footerStatus.calls.some((call) => call.method === "min_w" && call.args[0] === 0));
  assert(fixture.traces.has("scope-trigger"));
  assert(fixture.traces.has("roles-preview"));
  assert(fixture.traces.has("roles-save"));
});

test("arrow down advances the highlight and reveals it via scroll_to_item", () => {
  const fixture = controllerFixture(() => response());
  renderDeveloper(fixture);
  const draft = fixture.view.drafts.get("developer");
  draft.agentSelect.index = 0;
  const list = fixture.traces.get("role-developer-agent-list");
  const key = list.calls.find((call) => call.method === "on_key_down").args[0];
  key({ key: "down" }, fixture.cx);
  assert.equal(draft.agentSelect.index, 1);
  const scrollCalls = draft.agentSelect.scroll.calls.filter((call) => call.method === "scroll_to_item");
  assert(scrollCalls.some((call) => call.args[0] === 1),
    "arrow down must scroll_to_item the newly highlighted index");
});

test("inherit model label follows draft-selected agent before and after preview", () => {
  const fixture = controllerFixture(() => response());
  for (const data of [fixture.view.data, fixture.view.baseData]) {
    const row = data.roles.find((candidate) => candidate.role === "developer");
    row.agent = "claude"; row.model = "sonnet";
    row.upper_agent = "claude"; row.upper_model = "sonnet";
  }
  fixture.view.resetDrafts(fixture.cx);
  const row = fixture.view.data.roles.find((candidate) => candidate.role === "developer");
  const draft = fixture.view.drafts.get("developer");
  fixture.view.setAgent(row, draft, { value: "codex" }, fixture.cx);
  assert.equal(fixture.view.modelOptions(row, draft)[0].label, "继承 · codex 默认（待预览）");
  row.agent = "codex"; row.model = "codex-default";
  fixture.view.previewVersion = fixture.view.draftVersion;
  assert.equal(fixture.view.modelOptions(row, draft)[0].label, "继承 · codex-default");
});

test("existing explicit model reopens as its saved selector, not Custom", () => {
  const fixture = controllerFixture(() => response());
  for (const data of [fixture.view.data, fixture.view.baseData]) {
    const row = data.roles.find((candidate) => candidate.role === "developer");
    row.model = "private/custom-model";
    row.configured.model = { kind: "set", value: "private/custom-model" };
  }
  fixture.view.resetDrafts(fixture.cx);
  const row = fixture.view.data.roles.find((candidate) => candidate.role === "developer");
  const draft = fixture.view.drafts.get("developer");
  assert.equal(draft.modelKind, "set");
  assert.equal(draft.modelCustom, false);
  assert.equal(draft.model.value(), "private/custom-model");
  renderDeveloper(fixture);
  assert(!fixture.traces.has("role-developer-model-custom"));
  assert(fixture.view.modelOptions(row, draft).some((option) => option.value === "model:private/custom-model"));
  const modelProps = fixture.renderProps.find((props) => props.id === "role-developer-model");
  assert.equal(modelProps.value, "model:private/custom-model");
  assert.equal(modelProps.label, "private/custom-model");
});

test("dropdown state keeps two persistent focus handles and skips disabled options", () => {
  const fixture = controllerFixture(() => response());
  let next = 0;
  const state = fixture.dropdown.createDropdown({ focus_handle: () => ({ id: ++next }) });
  assert.equal(state.triggerFocus.id, 1);
  assert.equal(state.listFocus.id, 2);
  assert.equal(fixture.dropdown.selectableIndex([{ disabled: false }, { disabled: true }, { disabled: false }], 0, 1), 2);
  assert.equal(state.triggerFocus.id, 1);
});

test("native open highlights current nonzero option and Enter Escape restore focus", () => {
  const fixture = controllerFixture(() => response());
  renderDeveloper(fixture);
  clickTrace(fixture.traces.get("role-developer-agent-option-2"), fixture.cx);
  renderDeveloper(fixture);
  clickTrace(fixture.traces.get("role-developer-model-option-1"), fixture.cx);
  const draft = fixture.view.drafts.get("developer");
  assert.equal(draft.agent, "claude");
  assert.equal(draft.modelKind, "native");

  const focusBefore = draft.agentSelect.triggerFocus.focusCalls;
  assert(focusBefore >= 1, "pointer selection restores trigger focus");
  draft.agentSelect.index = 0;
  renderDeveloper(fixture);
  const select = fixture.traces.get("role-developer-agent");
  const openChange = select.calls.find((call) => call.method === "on_open_change").args[0];
  openChange(true, fixture.cx);
  assert.equal(draft.agentSelect.index, 2);
  const list = fixture.traces.get("role-developer-agent-list");
  const key = list.calls.find((call) => call.method === "on_key_down").args[0];
  key({ key: "enter" }, fixture.cx);
  assert.equal(draft.agent, "claude");
  assert.equal(draft.modelKind, "native", "confirming the current agent preserves the model selection");
  assert.equal(draft.agentSelect.open, false);
  assert.equal(draft.agentSelect.triggerFocus.focusCalls, focusBefore + 1);

  openChange(true, fixture.cx);
  assert.equal(draft.agentSelect.index, 2);
  key({ key: "escape" }, fixture.cx);
  assert.equal(draft.agentSelect.open, false);
  assert.equal(draft.agentSelect.triggerFocus.focusCalls, focusBefore + 2);
});

test("async catalog option changes rehighlight current value without selecting another", () => {
  const fixture = controllerFixture(() => response());
  const catalog = (models) => ({ agent: "codex", status: "cached", source: "cache",
    freshness: null, complete: false, message: null, models });
  fixture.view.catalogs.set("codex", catalog([
    { value: "m1", label: "M1", selectable: true, kind: "model" },
    { value: "m2", label: "M2", selectable: true, kind: "model" },
  ]));
  renderDeveloper(fixture);
  clickTrace(fixture.traces.get("role-developer-model-option-3"), fixture.cx);
  const draft = fixture.view.drafts.get("developer");
  const version = fixture.view.draftVersion;
  draft.modelSelect.open = true;
  fixture.view.catalogs.set("codex", catalog([
    { value: null, label: "No selector", selectable: false, kind: "model" },
    { value: "m1", label: "M1", selectable: true, kind: "model" },
    { value: "m2", label: "M2", selectable: true, kind: "model" },
  ]));
  renderDeveloper(fixture);
  assert.equal(draft.modelSelect.index, 4);
  assert.equal(draft.model.value(), "m2");
  assert.equal(fixture.view.draftVersion, version);
});

test("stale catalog result after target generation change is ignored", async () => {
  let finish;
  const pending = new Promise((resolve) => { finish = resolve; });
  const fixture = controllerFixture(() => response(), { immediate: true });
  fixture.view.backend.catalog = () => pending;
  fixture.view.ensureCatalog("codex", fixture.cx);
  await Promise.resolve();
  fixture.view.generation++;
  fixture.view.catalogPending.clear();
  finish({ agent: "codex", status: "cached", source: "old", freshness: null,
    complete: false, message: null, models: [] });
  await fixture.drain();
  assert.equal(fixture.view.catalogs.has("codex"), false);
});

test("queued save disables stale role clicks, then normal inherit preview save works", async () => {
  let previewCount = 0;
  let saveCount = 0;
  const fixture = controllerFixture((_target, request) => {
    if (request.op === "preview") {
      previewCount++;
      return developerAgentResponse(`preview-${previewCount}`, previewCount === 1 ? "set" : "inherit");
    }
    if (request.op === "save") {
      saveCount++;
      return developerAgentResponse(`saved-${saveCount}`, saveCount === 1 ? "set" : "inherit");
    }
    throw new Error(`unexpected ${request.op}`);
  });

  renderDeveloper(fixture);
  clickTrace(fixture.traces.get("role-developer-agent-option-2"), fixture.cx);
  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  fixture.view.save(fixture.cx);
  assert.equal(fixture.view.saving, true);

  renderDeveloper(fixture);
  const staleInherit = fixture.traces.get("role-developer-agent-option-0");
  assert(staleInherit.calls.some((call) => call.method === "disabled" && call.args[0] === true));
  const version = fixture.view.draftVersion;
  clickTrace(staleInherit, fixture.cx);
  assert.equal(fixture.view.drafts.get("developer").agentKind, "set");
  assert.equal(fixture.view.draftVersion, version);
  await fixture.drain();
  assert.equal(fixture.view.saving, false);
  assert.deepEqual(fixture.view.baseData.roles.find((row) => row.role === "developer").configured.agent,
    { kind: "set", value: "claude" });

  // A callback retained from the locked, pre-save frame is stale after reset.
  clickTrace(staleInherit, fixture.cx);
  assert.equal(fixture.view.drafts.get("developer").agentKind, "set");

  renderDeveloper(fixture);
  clickTrace(fixture.traces.get("role-developer-agent-option-0"), fixture.cx);
  assert.equal(fixture.view.drafts.get("developer").agentKind, "inherit");
  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  fixture.view.save(fixture.cx);
  await fixture.drain();
  assert.equal(previewCount, 2);
  assert.equal(saveCount, 2);
  assert.deepEqual(fixture.view.baseData.roles.find((row) => row.role === "developer").configured.agent,
    { kind: "inherit" });
});

test("in-flight failed save locks custom model input, reverts text, then unlocks", async () => {
  let rejectSave;
  const pendingSave = new Promise((_resolve, reject) => { rejectSave = reject; });
  const fixture = controllerFixture((_target, request) => {
    if (request.op === "preview") return response("project", "native-preview");
    if (request.op === "save") return pendingSave;
    throw new Error(`unexpected ${request.op}`);
  }, { immediate: true });

  renderDeveloper(fixture);
  clickTrace(fixture.traces.get("role-developer-model-option-2"), fixture.cx);
  const draft = fixture.view.drafts.get("developer");
  draft.model.emitChange("accepted-custom", fixture.cx);
  assert.equal(draft.modelKind, "set");
  assert.equal(draft.modelCustom, true);
  fixture.view.requestPreview(fixture.cx);
  await fixture.drain();
  fixture.view.save(fixture.cx);
  await Promise.resolve();
  assert.equal(fixture.view.saving, true);

  renderDeveloper(fixture);
  const input = fixture.traces.get("role-developer-model-custom");
  assert(input.calls.some((call) => call.method === "disabled" && call.args[0] === true));
  const version = fixture.view.draftVersion;
  draft.model.emitChange("must-not-stick", fixture.cx);
  assert.equal(draft.model.value(), draft.acceptedModelValue);
  assert.equal(draft.modelKind, "set");
  assert.equal(fixture.view.draftVersion, version);

  rejectSave(new Error("save failed"));
  await fixture.drain();
  assert.equal(fixture.view.saving, false);
  assert.match(fixture.view.error, /save failed/);
  // A delayed programmatic change caused by the locked-state revert must not
  // become a fresh explicit model edit after the failed save unlocks.
  draft.model.emitChange(draft.acceptedModelValue, fixture.cx);
  assert.equal(draft.modelKind, "set");
  assert.equal(fixture.view.draftVersion, version);
  draft.model.emitChange("accepted-after-failure", fixture.cx);
  assert.equal(draft.model.value(), "accepted-after-failure");
  assert.equal(draft.acceptedModelValue, "accepted-after-failure");
  assert.equal(draft.modelKind, "set");
  assert.equal(fixture.view.previewVersion, -1);
});

test("in-flight save retains old Space while Space transition loads new target", async () => {
  let finishSave;
  const pendingSave = new Promise((resolve) => { finishSave = resolve; });
  const fixture = controllerFixture((selected, request) => {
    if (request.op === "save") return pendingSave;
    if (request.op === "read") return response("project", "remote-read", selected.workspace);
    throw new Error(`unexpected ${request.op}`);
  }, { immediate: true });
  editDeveloper(fixture.view);
  fixture.view.previewVersion = fixture.view.draftVersion;
  fixture.view.save(fixture.cx);
  await Promise.resolve();
  fixture.setSpaces([{ id: "remote", name: "Remote", active: true, machine: "host", folder: "/remote" }]);
  fixture.view.syncTarget(fixture.cx);
  assert.equal(fixture.view.saving, false);
  await Promise.resolve();
  finishSave(response("project", "old-save", "/work"));
  await fixture.drain();
  const save = fixture.calls.find((call) => call.request.op === "save");
  assert.equal(save.target.machine, null);
  assert.equal(save.target.workspace, "/work");
  assert.equal(save.request.scope, "project");
  assert.equal(fixture.view.target.machine, "host");
  assert.equal(fixture.view.data.workspace, "/remote");
  assert.equal(fixture.view.saving, false);
});


test("popup role body has an intrinsic minimum height before async data loads", () => {
  const fixture = controllerFixture(() => response());
  fixture.view.data = null;
  fixture.view.baseData = null;
  const pending = [fixture.view.render(fixture.cx)];
  let body;
  while (pending.length) {
    const node = pending.pop();
    if (node?.calls?.some(call => call.method === "overflow_y_scrollbar")) { body = node; break; }
    if (Array.isArray(node?.childNodes)) pending.push(...node.childNodes);
  }
  assert.ok(body, "role body must exist in the loading popup");
  assert.ok(body.calls.some(call => call.method === "min_h" && call.args[0] === 420),
    "popup must reserve visible role space instead of shrinking to only header/footer");
});
