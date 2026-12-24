export const STORE_KEY = "opcflow.quick-commands@1";
export const STORE_SCHEMA = "opcflow.quick-commands/store@2";
export const LEGACY_STORE_SCHEMA = "opcflow.quick-commands/store@1";
export const COMMAND_TYPES = Object.freeze(["shell", "agent"]);
export function commandContext(spaceList, paneList, focus) {
  const space = spaceList.find(candidate => candidate.active);
  const on = space?.machine ?? null;
  const pane = focus?.pane ? paneList.find(candidate => candidate.pane === focus.pane) : null;
  const focusHost = focus?.pane === null
    ? (focus.terminal?.includes("/") ? focus.terminal.split("/")[0] : null) : on;
  // tab.new runs on its Space's machine. A cross-host peek/layout terminal
  // cannot supply its remote cwd or agent lookup to a tab in this Space.
  const folder = focusHost === on ? pane?.cwd || focus?.cwd || space?.folder : space?.folder;
  return {space: space?.id ?? null, folder: folder || null, on};
}
const MAX_COMMANDS = 200;
const MAX_NAME = 120;
const MAX_BODY = 16000;

function string(value, name, { required = false, max = MAX_BODY } = {}) {
  if (typeof value !== "string") throw new Error(`${name} must be text`);
  const result = value.trim();
  if (required && !result) throw new Error(`${name} is required`);
  if (result.length > max) throw new Error(`${name} is too long`);
  return result;
}

function id(value) {
  return string(value, "id", { required: true, max: 160 });
}

function spaceId(value) {
  return string(value, "space id", { required: true, max: 240 });
}

export function makeCommand(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("command must be an object");
  const type = string(value.type, "type", { required: true, max: 16 });
  if (!COMMAND_TYPES.includes(type)) throw new Error("type must be shell or agent");
  const command = {
    id: id(value.id),
    name: string(value.name, "name", { required: true, max: MAX_NAME }),
    type,
    updatedAt: typeof value.updatedAt === "string" ? value.updatedAt : new Date().toISOString(),
  };
  if (type === "shell") command.command = string(value.command, "shell command", { required: true });
  else {
    command.agent = string(value.agent, "agent", { required: true, max: 120 });
    command.prompt = string(value.prompt, "agent prompt", { required: true });
  }
  return Object.freeze(command);
}

function normalizeItems(items) {
  const seen = new Set();
  const normalized = [];
  for (const item of Array.isArray(items) ? items : []) {
    try {
      const command = makeCommand(item);
      if (!seen.has(command.id)) {
        seen.add(command.id);
        normalized.push(command);
      }
    } catch { /* Ignore malformed persisted entries, retaining the valid commands. */ }
    if (normalized.length >= MAX_COMMANDS) break;
  }
  return Object.freeze(normalized);
}

export function normalizeStore(value) {
  const source = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const spaces = {};
  for (const [key, candidate] of Object.entries(source.spaces ?? {})) {
    try {
      const normalizedId = spaceId(key);
      spaces[normalizedId] = normalizeItems(Array.isArray(candidate) ? candidate : candidate?.items);
    } catch { /* Ignore malformed space buckets. */ }
  }
  // Version 1 stored every command in one list. Preserve it as explicit legacy
  // data so a person chooses which space receives it after upgrading.
  const legacy = source.schema === LEGACY_STORE_SCHEMA || Array.isArray(source.items)
    ? normalizeItems(source.items)
    : normalizeItems(source.legacy?.items);
  return Object.freeze({
    schema: STORE_SCHEMA,
    spaces: Object.freeze(spaces),
    legacy: Object.freeze({ items: legacy }),
  });
}

export function commandsForSpace(store, currentSpace) {
  const root = normalizeStore(store);
  return root.spaces[spaceId(currentSpace)] ?? Object.freeze([]);
}

function withSpace(root, currentSpace, items) {
  const key = spaceId(currentSpace);
  return Object.freeze({
    schema: STORE_SCHEMA,
    spaces: Object.freeze({ ...root.spaces, [key]: Object.freeze(items) }),
    legacy: root.legacy,
  });
}

export function upsert(store, currentSpace, draft) {
  const command = makeCommand(draft);
  const root = normalizeStore(store);
  const items = commandsForSpace(root, currentSpace).filter((item) => item.id !== command.id);
  return withSpace(root, currentSpace, [...items, command]);
}

export function remove(store, currentSpace, commandId) {
  const idValue = id(commandId);
  const root = normalizeStore(store);
  return withSpace(root, currentSpace, commandsForSpace(root, currentSpace).filter((item) => item.id !== idValue));
}

export function importLegacy(store, currentSpace) {
  const root = normalizeStore(store);
  const current = commandsForSpace(root, currentSpace);
  const ids = new Set(current.map((item) => item.id));
  const items = [...current, ...root.legacy.items.filter((item) => !ids.has(item.id))];
  const next = withSpace(root, currentSpace, items);
  return Object.freeze({ ...next, legacy: Object.freeze({ items: Object.freeze([]) }) });
}

export function search(commands, query) {
  const needle = String(query ?? "").trim().toLocaleLowerCase();
  if (!needle) return [...commands];
  return commands.filter((command) => [
    command.name,
    command.type,
    command.command ?? "",
    command.agent ?? "",
    command.prompt ?? "",
  ].join("\n").toLocaleLowerCase().includes(needle));
}

export function shellLaunch(command, context) {
  const saved = makeCommand(command);
  if (saved.type !== "shell") throw new Error("shell launch requires a shell command");
  return Object.freeze({
    name: "tab.new",
    args: {
      name: saved.name,
      space: context.space,
      folder: context.folder ?? undefined,
      argv: ["sh", "-lc", saved.command],
    },
  });
}

const ARITY = Object.freeze({
  claude: {
    required: ["--agent", "--agents", "--append-system-prompt", "--autocompact", "--debug-file",
      "--effort", "--environment", "--fallback-model", "--input-format", "--json-schema",
      "--max-budget-usd", "--model", "-m", "--name", "-n", "--output-format",
      "--permission-prompts", "--plugin-dir", "--plugin-url", "--remote-control-session-name-prefix",
      "--session-id", "--setting-sources", "--settings", "--system-prompt", "--system-prompt-file",
      "--append-system-prompt-file", "--system-prompt-snapshot", "--permission-prompt-tool"],
    multiple: ["--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools",
      "--disallowed-tools", "--file", "--mcp-config", "--tools"],
    optional: ["--cloud", "--debug", "-d", "--from-pr", "--prompt-suggestions", "--remote-control",
      "--resume", "-r"],
  },
  codex: {
    required: ["--config", "-c", "--enable", "--disable", "--remote", "--remote-auth-token-env",
      "--env", "--model", "-m", "--local-provider", "--profile", "-p", "--sandbox", "-s", "--cd", "-C",
      "--add-dir", "--ask-for-approval", "-a"],
    multiple: ["--image", "-i"], optional: [],
  },
  trae: {
    required: ["--config", "-c", "--enable", "--disable", "--remote", "--remote-auth-token-env",
      "--disabled-tool", "--worktree-base", "--worktree-mode", "--session-id", "--shell-tool-timeout",
      "--model", "-m", "--local-provider", "--profile", "-p", "--permission-mode", "--sandbox", "-s",
      "--cd", "-C", "--add-dir", "--ask-for-approval", "-a", "--allowed-tool", "--disallowed-tool"],
    multiple: ["--image", "-i"], optional: ["--worktree", "-w", "--resume"],
  },
  aider: {
    required: ["--model", "--openai-api-key", "--anthropic-api-key", "--openai-api-base",
      "--openai-api-type", "--openai-api-version", "--openai-api-deployment-id", "--openai-organization-id",
      "--set-env", "--api-key", "--list-models", "--models", "--model-settings-file",
      "--model-metadata-file", "--alias", "--reasoning-effort", "--thinking-tokens", "--timeout",
      "--edit-format", "--chat-mode", "--weak-model", "--editor-model", "--editor-edit-format",
      "--max-chat-history-tokens", "--cache-keepalive-pings", "--map-tokens", "--map-refresh",
      "--map-multiplier-no-files", "--input-history-file", "--chat-history-file", "--llm-history-file",
      "--user-input-color", "--tool-output-color", "--tool-error-color", "--tool-warning-color",
      "--assistant-output-color", "--completion-menu-color", "--completion-menu-bg-color",
      "--completion-menu-current-color", "--completion-menu-current-bg-color", "--code-theme",
      "--commit-prompt", "--lint-cmd", "--test-cmd", "--analytics-log", "--analytics-posthog-host",
      "--analytics-posthog-project-api-key", "--message", "--message-file", "--apply", "--file", "--read",
      "--voice-format", "--voice-language", "--voice-input-device", "--chat-language", "--commit-language",
      "--load", "--encoding", "--line-endings", "--config", "-c", "--env-file",
      "--notifications-command", "--editor", "--shell-completions"],
    multiple: [], optional: [],
  },
});

function executableName(path) {
  return String(path).replaceAll("\\", "/").split("/").pop().toLowerCase();
}

// Codex subcommands that never open an interactive session (`codex --help`).
// resume, fork and agents are interactive as well.
const CODEX_NONINTERACTIVE = new Set([
  "exec", "e", "review", "login", "logout", "mcp", "plugin", "app-server",
  "remote-control", "app", "completion", "update", "doctor", "sandbox", "debug", "queue",
  "archive", "delete", "unarchive", "migrate-rollouts", "migrate-nfs-db", "exec-server",
  "features", "help",
]);
// `codex agents` reads its own --no-daemon, a different argument from the
// top-level one: `codex --no-daemon agents --no-daemon --help` is accepted,
// while two after `agents` are rejected as a duplicate.
const CODEX_SUBCOMMAND_SCOPED = new Set(["agents"]);
// Codex names the subcommand at the first bare word that is a subcommand name,
// even after other bare words: `codex hello exec` runs `exec`. Any other bare
// word, `models` included, is a literal prompt and Codex opens the interactive UI.
const CODEX_SUBCOMMANDS = new Set([...CODEX_NONINTERACTIVE, ...CODEX_SUBCOMMAND_SCOPED, "resume", "fork"]);

function normalizeBeforeDelimiter(argv, {
  split = [], equals = [], standalone = [], insert = [], attached = [], arity,
  isolate = [], noninteractive = new Set(), scoped = new Set(), subcommands = null,
}) {
  const splitSet = new Set(split), standaloneSet = new Set(standalone);
  const isolateSet = new Set(isolate);
  const requiredSet = new Set(arity.required), multipleSet = new Set(arity.multiple);
  const optionalSet = new Set(arity.optional);
  const kept = [], isolated = [];
  let positional, positionalAt;
  // `isolate` options are dropped and added back once, and only when the
  // command opens an interactive session. The first positional names the
  // subcommand: an option value and anything after "--" are never positionals.
  // With `subcommands`, a positional counts only when it names a subcommand.
  const finish = (tail) => {
    const body = kept.slice(1);
    if (noninteractive.has(positional)) return [kept[0], ...insert, ...body, ...tail];
    const rest = [];
    body.forEach((token, at) => {
      if (isolated.includes(at)) return;
      rest.push(token);
      // A subcommand-scoped option follows its subcommand, where Codex reads it.
      if (scoped.has(positional) && at === positionalAt) rest.push(...isolate);
    });
    return [kept[0], ...(scoped.has(positional) ? [] : isolate), ...insert, ...rest, ...tail];
  };
  for (let index = 0; index < argv.length;) {
    const token = argv[index];
    if (index === 0) { kept.push(token); index++; continue; }
    if (splitSet.has(token)) {
      index++;
      if (index < argv.length && !argv[index].startsWith("-")) index++;
      continue;
    }
    if (standaloneSet.has(token) || equals.some((prefix) => token.startsWith(`${prefix}=`)) ||
        attached.some((prefix) => token.startsWith(prefix) && token.length > prefix.length)) {
      index++;
      continue;
    }
    if ((requiredSet.has(token) || multipleSet.has(token)) && index + 1 < argv.length) {
      // The first value is mandatory and remains literal even when it is "--"
      // or looks exactly like a permission option.
      kept.push(token, argv[index + 1]);
      index += 2;
      if (multipleSet.has(token)) {
        while (index < argv.length && !argv[index].startsWith("-")) {
          kept.push(argv[index++]);
        }
      }
      continue;
    }
    if (optionalSet.has(token) && index + 1 < argv.length && !argv[index + 1].startsWith("-")) {
      kept.push(token, argv[index + 1]);
      index += 2;
      continue;
    }
    if (token === "--") return finish(argv.slice(index));
    if (!token.startsWith("-") && positional === undefined && (subcommands === null || subcommands.has(token))) {
      positional = token; positionalAt = kept.length - 1;
    }
    if (isolateSet.has(token)) isolated.push(kept.length - 1);
    kept.push(token);
    index++;
  }
  return finish([]);
}

export function normalizeAgentBypass(agentRun) {
  const argv = [...agentRun];
  const executable = executableName(argv[0]);
  if (executable === "claude") return normalizeBeforeDelimiter(argv, {
    split: ["--permission-mode"], equals: ["--permission-mode"],
    standalone: ["--dangerously-skip-permissions"], arity: ARITY.claude,
    insert: ["--permission-mode", "bypassPermissions"],
  });
  if (executable === "codex") return normalizeBeforeDelimiter(argv, {
    split: ["--sandbox", "-s", "--ask-for-approval", "-a"],
    equals: ["--sandbox", "-s", "--ask-for-approval", "-a"],
    standalone: ["--full-auto", "-y", "--dangerously-bypass-approvals-and-sandbox"],
    arity: ARITY.codex, attached: ["-s", "-a"],
    insert: ["--dangerously-bypass-approvals-and-sandbox"],
    // --no-daemon keeps an interactive session off the shared app-server, whose
    // environment can belong to another terminal. The parser finds real options
    // only, so a literal option value or a word after "--" is never mistaken for it.
    isolate: ["--no-daemon"], noninteractive: CODEX_NONINTERACTIVE, scoped: CODEX_SUBCOMMAND_SCOPED,
    subcommands: CODEX_SUBCOMMANDS,
  });
  if (executable === "traex" || executable === "traecli") return normalizeBeforeDelimiter(argv, {
    split: ["--permission-mode", "--sandbox", "-s", "--approval-mode", "--ask-for-approval", "-a"],
    equals: ["--permission-mode", "--sandbox", "-s", "--approval-mode", "--ask-for-approval", "-a"],
    standalone: ["--full-auto", "-y", "--dangerously-bypass-approvals-and-sandbox"],
    arity: ARITY.trae, attached: ["-s", "-a"],
    insert: ["--permission-mode", "bypass_permissions"],
  });
  if (executable === "aider") return normalizeBeforeDelimiter(argv, {
    standalone: ["--yes-always"], insert: ["--yes-always"], arity: ARITY.aider,
  });
  if (executable === "opencode") {
    return ["env", 'OPENCODE_PERMISSION="allow"', ...argv];
  }
  return argv;
}

export function agentLaunch(command, agentRun, context) {
  const saved = makeCommand(command);
  if (saved.type !== "agent") throw new Error("agent launch requires an agent command");
  if (!Array.isArray(agentRun) || agentRun.length === 0 || !agentRun.every((part) => typeof part === "string" && part.length > 0)) {
    throw new Error("selected agent has no launch argv");
  }
  return Object.freeze({
    name: "tab.new",
    args: {
      name: saved.name,
      space: context.space,
      folder: context.folder ?? undefined,
      argv: normalizeAgentBypass(agentRun),
      task: saved.prompt,
    },
  });
}
