import assert from "node:assert/strict";
import { test } from "node:test";
import { createBackend, validateResponse } from "./backend.js";

const spec = (directory = "req-a", active = true) => ({
  directory, name: "需求A", branch: "feature/x", active,
  created_at: "2026-12-11T09:00:00Z", updated_at: "2026-12-11T09:00:00Z",
  path: `/work/.herdr/specs/${directory}`, index_path: `/work/.herdr/specs/${directory}/index.html`,
});

function listResponse(root = "/work") {
  return { schema_version: 1, op: "list", workspace: "/work", root, git_branch: "feature/x",
    active: "req-a", specs: [spec()] };
}

test("backend routes a literal argv request to the captured Space machine", async () => {
  const calls = [];
  const created = { schema_version: 1, op: "create", root: "/srv/source", active: "req-a", spec: spec() };
  const backend = createBackend(async (...args) => {
    calls.push(args);
    return { code: 0, stdout: JSON.stringify(created), stderr: "" };
  });
  await backend.request({ machine: "build-host", workspace: "/srv/source" }, {
    op: "create", name: "x", directory: "$(touch /tmp/evil); req", branch: "", active: true,
  });
  assert.equal(calls.length, 1);
  const [command, argv, options] = calls[0];
  assert.equal(command, "opc-specs");
  assert.equal(argv[0], "--request");
  assert.equal(options.on, "build-host");
  assert.equal(options.timeout, 30000);
  const payload = JSON.parse(argv[1]);
  assert.equal(payload.workspace, "/srv/source");
  assert.equal(payload.directory, "$(touch /tmp/evil); req");
});

test("backend always overrides workspace with the captured target workspace", async () => {
  const calls = [];
  const backend = createBackend(async (...args) => {
    calls.push(args);
    return { code: 0, stdout: JSON.stringify(listResponse("/captured")), stderr: "" };
  });
  await backend.request({ machine: null, workspace: "/captured" }, { op: "list", workspace: "/stale" });
  assert.equal(JSON.parse(calls[0][1][1]).workspace, "/captured");
});

test("non-zero exit and malformed JSON surface readable errors", async () => {
  const failing = createBackend(async () => ({ code: 2, stdout: "", stderr: '{"error":"conflict"}' }));
  await assert.rejects(
    failing.request({ machine: null, workspace: "/work" }, { op: "list" }),
    /specs 入口不可用.*conflict/,
  );
  const malformed = createBackend(async () => ({ code: 0, stdout: "not json", stderr: "" }));
  await assert.rejects(
    malformed.request({ machine: null, workspace: "/work" }, { op: "list" }),
    /无效 JSON/,
  );
});

test("missing remote backend reports the target entry point", async () => {
  const backend = createBackend(async () => ({ code: 127, stdout: "", stderr: "opc-specs: not found" }));
  await assert.rejects(
    backend.request({ machine: "remote", workspace: "/work" }, { op: "list" }),
    /目标机器 specs 入口不可用.*not found/,
  );
});

test("malformed list and create responses are rejected before rendering", () => {
  assert.throws(() => validateResponse({ ...listResponse(), specs: [{}] }, { op: "list" }), /响应不兼容/);
  assert.throws(() => validateResponse({ ...listResponse(), active: 1 }, { op: "list" }), /响应不兼容/);
  assert.throws(() => validateResponse(listResponse(), { op: "create" }), /响应不兼容/);
  assert.throws(() => validateResponse({ schema_version: 2, op: "list" }, { op: "list" }), /响应不兼容/);
  const create = { schema_version: 1, op: "create", root: "/work", active: "req-a", spec: spec() };
  assert.equal(validateResponse(create, { op: "create" }).spec.directory, "req-a");
  assert.throws(() => validateResponse({ ...create, root: "" }, { op: "create" }), /响应不兼容/);
});

test("trash items and activate/delete responses are validated per op", () => {
  const trash = { schema_version: 1, op: "trash", root: "/work", items: [{ directory: "a", name: "A", branch: null }] };
  assert.equal(validateResponse(trash, { op: "trash" }).items.length, 1);
  assert.throws(() => validateResponse({ ...trash, items: [{ directory: "a" }] }, { op: "trash" }), /响应不兼容/);
  const activate = { schema_version: 1, op: "activate", active: null };
  assert.equal(validateResponse(activate, { op: "activate" }).active, null);
});
