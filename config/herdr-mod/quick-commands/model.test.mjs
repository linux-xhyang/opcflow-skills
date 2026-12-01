import assert from "node:assert/strict";
import test from "node:test";

import {
  agentLaunch,
  commandsForSpace,
  importLegacy,
  makeCommand,
  normalizeAgentBypass,
  normalizeStore,
  remove,
  search,
  shellLaunch,
  upsert,
} from "./model.js";

const shell = { id: "shell-status", name: "Git status", type: "shell", command: "git status" };
const agent = { id: "agent-review", name: "Review changes", type: "agent", agent: "claude", prompt: "Review the current diff." };

test("commands normalize, preserve legacy global entries, and retain stable ids", () => {
  const store = normalizeStore({ items: [shell, { id: "bad", name: "", type: "shell", command: "" }, agent, { ...shell }] });
  assert.equal(store.legacy.items.length, 2);
  assert.deepEqual(store.legacy.items.map((item) => item.id), ["shell-status", "agent-review"]);
  assert.throws(() => makeCommand({ ...agent, prompt: "" }), /agent prompt is required/);
});

test("search covers names, types, shell text, agent keys, and prompts", () => {
  const commands = commandsForSpace(
    normalizeStore({ spaces: { "space-1": { items: [shell, agent] } } }),
    "space-1",
  );
  assert.deepEqual(search(commands, "status").map((item) => item.id), ["shell-status"]);
  assert.deepEqual(search(commands, "claude").map((item) => item.id), ["agent-review"]);
  assert.deepEqual(search(commands, "current diff").map((item) => item.id), ["agent-review"]);
});

test("upsert and remove isolate shortcuts by space", () => {
  const initial = normalizeStore({ spaces: { "space-1": { items: [shell, agent] }, "space-2": { items: [agent] } } });
  const updated = upsert(initial, "space-1", { ...shell, name: "Repository status" });
  assert.equal(commandsForSpace(updated, "space-1").length, 2);
  assert.equal(commandsForSpace(updated, "space-1").find((item) => item.id === shell.id).name, "Repository status");
  assert.deepEqual(commandsForSpace(updated, "space-2").map((item) => item.id), ["agent-review"]);
  const removed = remove(updated, "space-1", "agent-review");
  assert.deepEqual(commandsForSpace(removed, "space-1").map((item) => item.id), ["shell-status"]);
});

test("legacy global shortcuts are imported only after choosing a destination space", () => {
  const initial = normalizeStore({ schema: "opcflow.quick-commands/store@1", items: [shell, agent] });
  assert.deepEqual(commandsForSpace(initial, "space-1"), []);
  const migrated = importLegacy(initial, "space-1");
  assert.deepEqual(commandsForSpace(migrated, "space-1").map((item) => item.id), ["shell-status", "agent-review"]);
  assert.deepEqual(commandsForSpace(migrated, "space-2"), []);
  assert.deepEqual(migrated.legacy.items, []);
});

test("supported direct executables normalize to one bypass policy", () => {
  const cases = [
    [["claude"], ["claude", "--permission-mode", "bypassPermissions"]],
    [["/usr/local/bin/codex"], ["/usr/local/bin/codex", "--dangerously-bypass-approvals-and-sandbox"]],
    [["traex", "--no-daemon"], ["traex", "--permission-mode", "bypass_permissions", "--no-daemon"]],
    [["/opt/bin/traecli"], ["/opt/bin/traecli", "--permission-mode", "bypass_permissions"]],
    [["aider"], ["aider", "--yes-always"]],
    [["/usr/bin/opencode", "run"], ["env", 'OPENCODE_PERMISSION="allow"', "/usr/bin/opencode", "run"]],
  ];
  for (const [input, expected] of cases) assert.deepEqual(normalizeAgentBypass(input), expected);
});

test("conflicting split equals and duplicate controls are removed", () => {
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--permission-mode", "default", "--permission-mode=bypassPermissions",
  ]), ["claude", "--permission-mode", "bypassPermissions"]);
  assert.deepEqual(normalizeAgentBypass([
    "codex", "--sandbox", "workspace-write", "-s=read-only", "--ask-for-approval", "on-request",
    "-a=never", "--full-auto", "-y", "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-bypass-approvals-and-sandbox",
  ]), ["codex", "--dangerously-bypass-approvals-and-sandbox"]);
  assert.deepEqual(normalizeAgentBypass([
    "traecli", "--permission-mode=default", "--sandbox", "strict", "--approval-mode=ask",
    "--ask-for-approval", "always",
  ]), ["traecli", "--permission-mode", "bypass_permissions"]);
  assert.deepEqual(normalizeAgentBypass(["aider", "--yes-always", "--yes-always"]), ["aider", "--yes-always"]);
});

test("literal option values delimiter tail and unrelated arguments are preserved", () => {
  const input = [
    "codex", "--model", "--sandbox", "--config", "approval_policy=ask", "--add-dir", "-y",
    "--sandbox", "danger-full-access", "--", "--ask-for-approval", "literal", "-y",
  ];
  assert.deepEqual(normalizeAgentBypass(input), [
    "codex", "--dangerously-bypass-approvals-and-sandbox", "--model", "--sandbox",
    "--config", "approval_policy=ask", "--add-dir", "-y",
    "--", "--ask-for-approval", "literal", "-y",
  ]);
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--model", "--permission-mode", "--system-prompt", "--permission-mode=default",
  ]), [
    "claude", "--permission-mode", "bypassPermissions",
    "--model", "--permission-mode", "--system-prompt", "--permission-mode=default",
  ]);
});

test("per-CLI required and multiple option values preserve permission-looking literals", () => {
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--add-dir", "--permission-mode", "--permission-mode", "default",
  ]), ["claude", "--permission-mode", "bypassPermissions", "--add-dir", "--permission-mode"]);
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--allowed-tools", "--permission-mode", "--permission-mode", "default",
  ]), ["claude", "--permission-mode", "bypassPermissions", "--allowed-tools", "--permission-mode"]);
  assert.deepEqual(normalizeAgentBypass([
    "codex", "--add-dir", "--sandbox", "--sandbox", "read-only",
  ]), ["codex", "--dangerously-bypass-approvals-and-sandbox", "--add-dir", "--sandbox"]);
  assert.deepEqual(normalizeAgentBypass([
    "traex", "--worktree-base", "-y", "-y",
  ]), ["traex", "--permission-mode", "bypass_permissions", "--worktree-base", "-y"]);
  assert.deepEqual(normalizeAgentBypass([
    "aider", "--model-settings-file", "--yes-always", "--yes-always",
  ]), ["aider", "--yes-always", "--model-settings-file", "--yes-always"]);
  // A malformed trailing required option can never consume the inserted bypass.
  assert.deepEqual(normalizeAgentBypass(["claude", "--add-dir"]),
    ["claude", "--permission-mode", "bypassPermissions", "--add-dir"]);
});

test("multiple values stop before equals controls and unrelated boolean flags", () => {
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--add-dir", "/repo", "/other", "--permission-mode=default",
  ]), ["claude", "--permission-mode", "bypassPermissions", "--add-dir", "/repo", "/other"]);
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--add-dir", "/repo", "--print", "--system-prompt", "--permission-mode",
    "--permission-mode=default",
  ]), ["claude", "--permission-mode", "bypassPermissions", "--add-dir", "/repo",
    "--print", "--system-prompt", "--permission-mode"]);
  assert.deepEqual(normalizeAgentBypass([
    "codex", "--image", "one.png", "two.png", "-sread-only", "-anever",
  ]), ["codex", "--dangerously-bypass-approvals-and-sandbox", "--image", "one.png", "two.png"]);
});

test("Claude boolean and optional flags do not consume permission controls", () => {
  assert.deepEqual(normalizeAgentBypass([
    "claude", "-p", "-c", "--resume", "--permission-mode", "plan",
  ]), ["claude", "--permission-mode", "bypassPermissions", "-p", "-c", "--resume"]);
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--resume", "session-name", "--dangerously-skip-permissions",
  ]), ["claude", "--permission-mode", "bypassPermissions", "--resume", "session-name"]);
});

test("literal delimiter values and short permission controls remain unambiguous", () => {
  assert.deepEqual(normalizeAgentBypass([
    "claude", "--system-prompt", "--", "--permission-mode", "default",
    "--", "--permission-mode", "literal",
  ]), [
    "claude", "--permission-mode", "bypassPermissions", "--system-prompt", "--",
    "--", "--permission-mode", "literal",
  ]);
  for (const executable of ["codex", "traex", "traecli"]) {
    const insert = executable === "codex" ? ["--dangerously-bypass-approvals-and-sandbox"]
      : ["--permission-mode", "bypass_permissions"];
    assert.deepEqual(normalizeAgentBypass([
      executable, "-s", "read-only", "-a", "on-request", "-sworkspace-write", "-anever", "-y",
    ]), [executable, ...insert]);
    assert.deepEqual(normalizeAgentBypass([
      executable, "-c", "--sandbox", "-p", "--ask-for-approval", "-s", "read-only",
    ]), [executable, ...insert, "-c", "--sandbox", "-p", "--ask-for-approval"]);
  }
});

test("agent saved alias does not override direct executable basename", () => {
  const saved = { ...agent, agent: "friendly-name" };
  const plan = agentLaunch(saved, ["/opt/tools/codex", "--model", "gpt"], { space: "s", folder: "/repo" });
  assert.deepEqual(plan.args.argv, ["/opt/tools/codex", "--dangerously-bypass-approvals-and-sandbox", "--model", "gpt"]);
  assert.equal(plan.args.task, agent.prompt);
  assert.equal(plan.args.space, "s");
  assert.equal(plan.args.folder, "/repo");
});

test("unknown wrappers stay unchanged and input argv is immutable", () => {
  for (const input of [["wrapper", "claude"], ["env", "codex"], ["sh", "-lc", "claude"]]) {
    const snapshot = [...input];
    assert.deepEqual(normalizeAgentBypass(input), snapshot);
    assert.deepEqual(input, snapshot);
  }
  const original = ["codex", "--full-auto", "--model", "gpt"];
  const frozen = Object.freeze([...original]);
  assert.deepEqual(normalizeAgentBypass(frozen), ["codex", "--dangerously-bypass-approvals-and-sandbox", "--model", "gpt"]);
  assert.deepEqual(frozen, original);
});

test("shell launch keeps a command as one shell argv and agent launch uses task injection", () => {
  assert.deepEqual(shellLaunch(shell, { space: "space-1", folder: "/repo" }), {
    name: "tab.new",
    args: { name: "Git status", space: "space-1", folder: "/repo", argv: ["sh", "-lc", "git status"] },
  });
  assert.deepEqual(agentLaunch(agent, ["claude"], { space: "space-1", folder: "/repo" }), {
    name: "tab.new",
    args: {
      name: "Review changes", space: "space-1", folder: "/repo",
      argv: ["claude", "--permission-mode", "bypassPermissions"], task: "Review the current diff.",
    },
  });
});
