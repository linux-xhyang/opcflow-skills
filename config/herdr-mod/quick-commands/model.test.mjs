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
    [["/usr/local/bin/codex"], ["/usr/local/bin/codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox"]],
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
  ]), ["codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox"]);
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
    "codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox", "--model", "--sandbox",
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
  ]), ["codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox", "--add-dir", "--sandbox"]);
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
  ]), ["codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox", "--image", "one.png", "two.png"]);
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
    const insert = executable === "codex" ? ["--no-daemon", "--dangerously-bypass-approvals-and-sandbox"]
      : ["--permission-mode", "bypass_permissions"];
    assert.deepEqual(normalizeAgentBypass([
      executable, "-s", "read-only", "-a", "on-request", "-sworkspace-write", "-anever", "-y",
    ]), [executable, ...insert]);
    assert.deepEqual(normalizeAgentBypass([
      executable, "-c", "--sandbox", "-p", "--ask-for-approval", "-s", "read-only",
    ]), [executable, ...insert, "-c", "--sandbox", "-p", "--ask-for-approval"]);
  }
});

test("Codex launch keeps exactly one no-daemon option before the delimiter", () => {
  const isolated = "--no-daemon", bypass = "--dangerously-bypass-approvals-and-sandbox";
  // Direct name, absolute path, an existing option and repeated options.
  for (const input of [
    ["codex"], ["/opt/tools/codex"], ["codex", "--no-daemon"],
    ["codex", "--no-daemon", "--no-daemon", "--no-daemon"],
  ]) {
    const snapshot = [...input];
    assert.deepEqual(normalizeAgentBypass(input), [input[0], isolated, bypass]);
    assert.deepEqual(input, snapshot);
  }
  // A required option's value stays literal even when it equals the option.
  assert.deepEqual(normalizeAgentBypass(["codex", "--model", "--no-daemon"]),
    ["codex", isolated, bypass, "--model", "--no-daemon"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "-c", "--no-daemon", "--no-daemon"]),
    ["codex", isolated, bypass, "-c", "--no-daemon"]);
  // After "--" it is a positional argument, never a launch option.
  assert.deepEqual(normalizeAgentBypass(["codex", "--", "--no-daemon"]),
    ["codex", isolated, bypass, "--", "--no-daemon"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "--no-daemon", "--", "--no-daemon", "--no-daemon"]),
    ["codex", isolated, bypass, "--", "--no-daemon", "--no-daemon"]);
  // The executable path is never rewritten, even when it contains the word.
  assert.deepEqual(normalizeAgentBypass(["/opt/no-daemon/bin/codex"]),
    ["/opt/no-daemon/bin/codex", isolated, bypass]);
  // The Codex rule leaves other CLIs and unknown wrappers alone.
  assert.deepEqual(normalizeAgentBypass(["claude", "--no-daemon"]),
    ["claude", "--permission-mode", "bypassPermissions", "--no-daemon"]);
  assert.deepEqual(normalizeAgentBypass(["traex", "--no-daemon"]),
    ["traex", "--permission-mode", "bypass_permissions", "--no-daemon"]);
  for (const input of [["wrapper", "codex", "--no-daemon"], ["env", "codex"], ["sh", "-lc", "codex"]]) {
    assert.deepEqual(normalizeAgentBypass(input), input);
  }
  // The saved Quick Command reaches the new tab through the same normalization.
  const plan = agentLaunch({ ...agent, agent: "codex" }, ["codex", "--no-daemon"], { space: "s", folder: "/repo" });
  assert.deepEqual(plan.args.argv, ["codex", isolated, bypass]);
});

test("Codex noninteractive subcommands keep the baseline argv without no-daemon", () => {
  const bypass = "--dangerously-bypass-approvals-and-sandbox";
  // Each result is what the normalizer produced before the isolation flag existed.
  const cases = [
    [["codex", "exec", "describe this"], ["codex", bypass, "exec", "describe this"]],
    [["codex", "e", "--no-daemon", "prompt"], ["codex", bypass, "e", "--no-daemon", "prompt"]],
    [["codex", "review", "p"], ["codex", bypass, "review", "p"]],
    [["codex", "review", "--no-daemon"], ["codex", bypass, "review", "--no-daemon"]],
    [["codex", "app-server"], ["codex", bypass, "app-server"]],
    [["codex", "login"], ["codex", bypass, "login"]],
    [["/opt/bin/codex", "exec", "x"], ["/opt/bin/codex", bypass, "exec", "x"]],
    // Options and their values precede the subcommand; permission flow is unchanged.
    [["codex", "--model", "x", "exec", "p"], ["codex", bypass, "--model", "x", "exec", "p"]],
    [["codex", "-c", "a=b", "mcp", "list"], ["codex", bypass, "-c", "a=b", "mcp", "list"]],
    [["codex", "-s", "read-only", "exec", "p"], ["codex", bypass, "exec", "p"]],
    // A flag the program already had is left where it is.
    [["codex", "--no-daemon", "exec", "p"], ["codex", bypass, "--no-daemon", "exec", "p"]],
    [["codex", "--no-daemon", "--no-daemon", "review", "p"],
     ["codex", bypass, "--no-daemon", "--no-daemon", "review", "p"]],
    [["codex", "-c", "exec", "review"], ["codex", bypass, "-c", "exec", "review"]],
  ];
  for (const [input, expected] of cases) assert.deepEqual(normalizeAgentBypass(input), expected);
});

test("Codex option values delimiter words and literal prompts are not subcommands", () => {
  const isolated = "--no-daemon", bypass = "--dangerously-bypass-approvals-and-sandbox";
  for (const input of [
    ["codex", "--model", "exec"], ["codex", "-c", "exec", "review this"], ["codex", "--", "exec"],
    ["codex", "review this code"], ["codex", "resume", "--last"], ["codex", "fork", "id"],
  ]) {
    const out = normalizeAgentBypass(input);
    assert.deepEqual(out, [input[0], isolated, bypass, ...input.slice(1)]);
  }
  // `models` is not a subcommand of the installed Codex CLI: it is a literal prompt.
  assert.deepEqual(normalizeAgentBypass(["codex", "models"]), ["codex", isolated, bypass, "models"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "--no-daemon", "models"]), ["codex", isolated, bypass, "models"]);
});

test("Codex --env takes a value on both sides of the subcommand boundary", () => {
  const bypass = "--dangerously-bypass-approvals-and-sandbox", isolated = "--no-daemon";
  // The value is not a subcommand: these open the interactive CLI.
  for (const input of [["codex", "--env", "agents"], ["codex", "--cloud", "--env", "exec"], ["codex", "--env"]]) {
    assert.deepEqual(normalizeAgentBypass(input), ["codex", isolated, bypass, ...input.slice(1)]);
  }
  // A real option after the value is still deduplicated.
  assert.deepEqual(normalizeAgentBypass(["codex", "--env", "saved", "--no-daemon"]),
    ["codex", isolated, bypass, "--env", "saved"]);
  // The value is consumed, so the next word is the subcommand.
  assert.deepEqual(normalizeAgentBypass(["codex", "--env", "saved", "exec", "p"]),
    ["codex", bypass, "--env", "saved", "exec", "p"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "--env", "saved", "e", "p"]),
    ["codex", bypass, "--env", "saved", "e", "p"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "--env", "saved", "review", "p"]),
    ["codex", bypass, "--env", "saved", "review", "p"]);
});

test("Codex flag options and delimiter values do not hide or fake a subcommand", () => {
  const bypass = "--dangerously-bypass-approvals-and-sandbox", isolated = "--no-daemon";
  // Flags from `codex --help` take no value; the word after them is the subcommand.
  for (const flag of ["--strict-config", "--cloud", "--worktree", "--oss", "--search", "--approve-for-me",
    "--dangerously-bypass-hook-trust", "--no-alt-screen"]) {
    assert.deepEqual(normalizeAgentBypass(["codex", flag, "exec", "p"]), ["codex", bypass, flag, "exec", "p"]);
  }
  // A required option keeps "--" as its literal value; the next word is then a positional.
  for (const option of ["--env", "--model", "-c", "--add-dir"]) {
    assert.deepEqual(normalizeAgentBypass(["codex", option, "--", "exec"]),
      ["codex", bypass, option, "--", "exec"]);
  }
  // After the delimiter everything is a literal prompt.
  assert.deepEqual(normalizeAgentBypass(["codex", "--", "--env", "exec"]),
    ["codex", isolated, bypass, "--", "--env", "exec"]);
});

test("Codex agents keeps one no-daemon after the subcommand, where Codex reads it", () => {
  const bypass = "--dangerously-bypass-approvals-and-sandbox";
  const expected = ["codex", bypass, "agents", "--no-daemon"];
  // Bare, already supplied once, supplied twice, supplied before the subcommand, or both.
  for (const input of [["codex", "agents"], ["codex", "agents", "--no-daemon"],
    ["codex", "agents", "--no-daemon", "--no-daemon"], ["codex", "--no-daemon", "agents"],
    ["codex", "--no-daemon", "agents", "--no-daemon"], ["codex", "--no-daemon", "--no-daemon", "agents"]]) {
    const snapshot = [...input];
    assert.deepEqual(normalizeAgentBypass(input), expected);
    assert.deepEqual(input, snapshot);
  }
  // Other options, option values and delimiter tails stay in place.
  assert.deepEqual(normalizeAgentBypass(["codex", "agents", "--no-alt-screen"]),
    ["codex", bypass, "agents", "--no-daemon", "--no-alt-screen"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "--env", "saved", "agents"]),
    ["codex", bypass, "--env", "saved", "agents", "--no-daemon"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "agents", "--env", "--no-daemon"]),
    ["codex", bypass, "agents", "--no-daemon", "--env", "--no-daemon"]);
  assert.deepEqual(normalizeAgentBypass(["codex", "agents", "--", "--no-daemon"]),
    ["codex", bypass, "agents", "--no-daemon", "--", "--no-daemon"]);
  // The permission flag stays before the subcommand, where it was always placed.
  assert.deepEqual(normalizeAgentBypass(["/opt/bin/codex", "agents"]),
    ["/opt/bin/codex", bypass, "agents", "--no-daemon"]);
});

test("Codex names the subcommand at the first bare word that is one, after other bare words", () => {
  const isolated = "--no-daemon", bypass = "--dangerously-bypass-approvals-and-sandbox";
  // `codex hello exec` runs `exec`; the first subcommand name wins over a later one.
  for (const [input, expected] of [
    [["codex", "hello", "exec", "review"], ["codex", bypass, "hello", "exec", "review"]],
    [["codex", "hello", "review", "exec"], ["codex", bypass, "hello", "review", "exec"]],
    [["codex", "hello", "e", "p"], ["codex", bypass, "hello", "e", "p"]],
    [["codex", "hello", "exec", "agents"], ["codex", bypass, "hello", "exec", "agents"]],
    [["codex", "hello", "--no-daemon", "exec"], ["codex", bypass, "hello", "--no-daemon", "exec"]],
    // An equals-form option takes no next word, so the bare words stay positionals.
    [["codex", "--image=a.png", "b.png", "exec"], ["codex", bypass, "--image=a.png", "b.png", "exec"]],
    [["codex", "--image=a.png", "b.png", "review"], ["codex", bypass, "--image=a.png", "b.png", "review"]],
    // A split multi-value option consumes every following bare word, `exec` included.
    [["codex", "--image", "a.png", "exec"], ["codex", isolated, bypass, "--image", "a.png", "exec"]],
    [["codex", "--image", "a.png", "b.png", "exec"], ["codex", isolated, bypass, "--image", "a.png", "b.png", "exec"]],
    // A required option's value is consumed before the subcommand is looked for.
    [["codex", "--env", "hello", "exec", "p"], ["codex", bypass, "--env", "hello", "exec", "p"]],
    [["codex", "--model", "hello", "exec"], ["codex", bypass, "--model", "hello", "exec"]],
  ]) assert.deepEqual(normalizeAgentBypass(input), expected);
  // Interactive roots are found the same way and keep one option at index 1.
  for (const input of [["codex", "hello", "resume", "--last"], ["codex", "hello", "fork", "id"]]) {
    assert.deepEqual(normalizeAgentBypass(input), ["codex", isolated, bypass, ...input.slice(1)]);
  }
  // Bare words that name no subcommand are a literal prompt, alone or before "--".
  for (const input of [["codex", "hello"], ["codex", "hello", "models"], ["codex", "hello", "--", "exec"]]) {
    assert.deepEqual(normalizeAgentBypass(input), ["codex", isolated, bypass, ...input.slice(1)]);
  }
});

test("Codex agents is isolated after other bare words with one scoped no-daemon", () => {
  const bypass = "--dangerously-bypass-approvals-and-sandbox";
  const expected = ["codex", bypass, "hello", "agents", "--no-daemon"];
  // Bare, supplied before the other bare word, supplied after the subcommand, or both.
  for (const input of [["codex", "hello", "agents"], ["codex", "--no-daemon", "hello", "agents"],
    ["codex", "hello", "agents", "--no-daemon"], ["codex", "--no-daemon", "hello", "agents", "--no-daemon"]]) {
    const snapshot = [...input];
    assert.deepEqual(normalizeAgentBypass(input), expected);
    assert.deepEqual(input, snapshot);
  }
  // The option follows the subcommand, not the bare words before it.
  assert.deepEqual(normalizeAgentBypass(["codex", "--image=a.png", "b.png", "agents"]),
    ["codex", bypass, "--image=a.png", "b.png", "agents", "--no-daemon"]);
  // A noninteractive name before `agents` wins, and `agents` then gets no scoped option.
  assert.deepEqual(normalizeAgentBypass(["codex", "hello", "review", "agents"]),
    ["codex", bypass, "hello", "review", "agents"]);
});

test("agent saved alias does not override direct executable basename", () => {
  const saved = { ...agent, agent: "friendly-name" };
  const plan = agentLaunch(saved, ["/opt/tools/codex", "--model", "gpt"], { space: "s", folder: "/repo" });
  assert.deepEqual(plan.args.argv, ["/opt/tools/codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox", "--model", "gpt"]);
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
  assert.deepEqual(normalizeAgentBypass(frozen), ["codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox", "--model", "gpt"]);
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
