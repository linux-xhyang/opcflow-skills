import assert from "node:assert/strict";
import { test } from "node:test";
import { activeTarget, responseIsCurrent } from "./model.js";

test("active target uses the focused CLI pane cwd in the active Space", () => {
  const spaces = [{ id: "s", active: true, machine: null, folder: "/stale", name: "P",
    tabs: [{ id: "tab1", active: true }, { id: "tab2" }] }];
  const panes = [
    { pane: "p2", tab: "tab2", cwd: "/repo/b" },
    { pane: "p1", tab: "tab1", cwd: "/repo/a" },
  ];
  const target = activeTarget(spaces, panes, { space: "s", pane: "p2", cwd: "/repo/b" });
  assert.equal(target.workspace, "/repo/b");
  assert.equal(target.key, JSON.stringify(["s", null, "/repo/b"]));
});

test("active target falls back to a CLI pane in the active tab", () => {
  const spaces = [{ id: "s", active: true, machine: null, name: "P",
    tabs: [{ id: "tab1", active: true }, { id: "tab2" }] }];
  const panes = [
    { pane: "p2", tab: "tab2", cwd: "/repo/b" },
    { pane: "p1", tab: "tab1", cwd: "/repo/a" },
  ];
  // Overlay focus (no focused pane): use the active tab's CLI pane.
  assert.equal(activeTarget(spaces, panes, { space: "s", pane: null }).workspace, "/repo/a");
});

test("no CLI cwd yields a null workspace, never the saved folder", () => {
  const spaces = [{ id: "s", active: true, machine: null, folder: "/folder", name: "P", tabs: [] }];
  const target = activeTarget(spaces, [], null);
  assert.equal(target.workspace, null);
  assert.equal(target.key, JSON.stringify(["s", null, ""]));
});

test("a focused pane from another Space is ignored (other-Space peek)", () => {
  const spaces = [{ id: "s", active: true, machine: null, name: "P",
    tabs: [{ id: "tab1", active: true }] }];
  const panes = [
    { pane: "p1", tab: "tab1", cwd: "/active/repo" },
    { pane: "peek", tab: "tabX", cwd: "/other/repo" },
  ];
  // focus points at another Space's pane (tabX is not in the active Space's tabs).
  const target = activeTarget(spaces, panes, { space: "s", pane: "peek" });
  assert.equal(target.workspace, "/active/repo");
});

test("machine participates in target identity so local and remote never match", () => {
  const local = activeTarget([{ id: "s", active: true, machine: null, tabs: [] }]);
  const remote = activeTarget([{ id: "s", active: true, machine: "host", tabs: [] }]);
  assert.equal(local.machine, null);
  assert.equal(remote.machine, "host");
  assert.notEqual(local.key, remote.key);
  assert.equal(responseIsCurrent(local, remote, 3, 3), false);
  assert.equal(responseIsCurrent(local, local, 2, 3), false);
  assert.equal(responseIsCurrent(remote, remote, 3, 3), true);
});

test("an inactive tab does not supply cwd when the current tab has no CLI", () => {
  const spaces = [{id:"s",active:true,machine:null,folder:"/old",tabs:[{id:"current",active:true},{id:"other"}]}];
  const panes = [{pane:"p",terminal:"t1",tab:"other",cwd:"/wrong"}];
  assert.equal(activeTarget(spaces, panes, null).workspace, null);
});

test("a remote peek does not select a local CLI project", () => {
  const spaces = [{id:"s",active:true,machine:null,tabs:[{id:"tab",active:true}]}];
  const panes = [{pane:"p",terminal:"t1",tab:"tab",cwd:"/local"}];
  assert.equal(activeTarget(spaces, panes, {space:"s",pane:"p",terminal:"t1",shown:"remote/t2"}).workspace, null);
});

test("overlay CLI identity uses its live pane rather than a stale focus cwd", () => {
  const spaces = [{id:"s",active:true,machine:null,tabs:[{id:"tab",active:true}]}];
  const panes = [{pane:"p",terminal:"t1",tab:"tab",cwd:"/live"}];
  assert.equal(activeTarget(spaces, panes, {space:"s",pane:null,terminal:"t1",cwd:"/stale"}).workspace, "/live");
});
