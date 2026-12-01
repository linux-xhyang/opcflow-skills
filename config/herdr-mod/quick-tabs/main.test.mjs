import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import .*;\n/gm, "")
  .replace("export default class Tabs", "class Tabs");

function element(kind, registry) {
  const state = { kind, calls: [], childNodes: [] };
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
