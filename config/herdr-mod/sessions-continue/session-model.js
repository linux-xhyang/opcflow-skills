export const CLI_META = {
  traex: "TraeX",
  claude: "Claude",
  codex: "Codex",
  grok: "Grok",
  cursor: "Cursor",
  pi: "pi",
  antigravity: "Antigravity",
  opencode: "OpenCode",
  kimi: "Kimi",
  kiro: "Kiro",
  goose: "Goose",
  gemini: "Gemini",
  "copilot-cli": "Copilot CLI",
  "copilot-vscode": "Copilot VSCode",
  crush: "Crush",
  vibe: "Vibe",
};
export const APP_TO_CLI = {
  traecli: "traex",
  traex: "traex",
  "traex-tui": "traex",
  "claude-code": "claude",
  claude: "claude",
  ...Object.fromEntries(Object.keys(CLI_META).map((k) => [k, k])),
};
export const sessionKey = (s) =>
  JSON.stringify([s.machine ?? null, s.cli, s.id]);
export const normalizePath = (path) => {
  const raw = (path || "").replace(/\\/g, "/");
  const parts = [];
  for (const part of raw.split("/")) {
    if (!part || part === ".") continue;
    if (part === ".." && parts.length && parts.at(-1) !== "..") parts.pop();
    else if (part !== ".." || !raw.startsWith("/")) parts.push(part);
  }
  return (raw.startsWith("/") ? "/" : "") + parts.join("/");
};
export const containsPath = (root, path) => {
  root = normalizePath(root);
  path = normalizePath(path);
  return Boolean(
    root &&
      path &&
      (path === root || path.startsWith(root === "/" ? "/" : root + "/")),
  );
};
export const contextKey = (c) => JSON.stringify([c.id, c.machine, c.roots]);

export function activeContext(spaceList, paneList) {
  const s = spaceList.find((s) => s.active);
  if (!s) return { id: null, machine: null, name: "当前 Space", roots: [] };
  const tabs = new Set((s.tabs ?? []).map((t) => t.id));
  const live = paneList
    .filter((p) => tabs.has(p.tab) && p.cwd)
    .map((p) => normalizePath(p.cwd));
  const all = [
    ...new Set(
      (live.length ? live : [normalizePath(s.folder)]).filter(Boolean),
    ),
  ];
  return {
    id: s.id,
    machine: s.machine ?? null,
    name: s.name || "当前 Space",
    roots: all.filter((p) => !all.some((r) => r !== p && containsPath(r, p))),
  };
}

export function addressMachine(address) {
  return String(address || "").includes("/")
    ? String(address).split("/")[0]
    : null;
}
export const sameHost = (address, machine) =>
  addressMachine(address) === (machine ?? null);

const programAgent = (argv) => {
  const exe = String(argv?.[0] || "")
    .split(/[\\/]/)
    .pop()
    .replace(/\.exe$/, "");
  return APP_TO_CLI[exe] ?? exe;
};
export function runsSession(argv, s) {
  if (!Array.isArray(argv) || programAgent(argv) !== s.cli) return false;
  const at = argv.indexOf(s.id);
  if (at < 1) return false;
  if (argv.includes("--fork-session") && argv[at - 1] === "--resume")
    return false;
  // An ID appearing in an arbitrary task/prompt is not evidence of resume.
  return (
    argv[at - 1] === "resume" ||
    argv[at - 1] === "--resume" ||
    argv[at - 1] === "-r" ||
    argv[at - 1] === "--session-id" ||
    (s.cli === "pi" && argv[at - 1] === "--session")
  );
}

export function findOpen(s, terminals) {
  return (
    terminals.find((t) => {
      if (t.state !== "live" || !sameHost(t.address ?? t.id, s.machine))
        return false;
      const front = t.foreground?.argv ?? [];
      const labels = t.labels ?? {};
      const cli =
        labels["sessions.agent"] ?? APP_TO_CLI[t.app] ?? programAgent(front);
      const id = labels["sessions.id"] ?? labels["herdr-mobile-relay.session"];
      if (
        id === s.id &&
        cli === s.cli &&
        (programAgent(front) === s.cli ||
          (t.program?.agent === true && t.program?.key === s.cli))
      )
        return true;
      if (runsSession(front, s)) return true;
      return t.program?.shell === false && runsSession(t.argv, s);
    }) ?? null
  );
}

export function bestSpace(s, spaces, panes) {
  let best = null,
    length = -1;
  for (const sp of spaces) {
    if ((sp.machine ?? null) !== (s.machine ?? null)) continue;
    const tabs = new Set((sp.tabs ?? []).map((t) => t.id));
    const roots = [
      sp.folder,
      ...panes.filter((p) => tabs.has(p.tab)).map((p) => p.cwd),
    ].filter(Boolean);
    for (const root of roots)
      if (containsPath(root, s.cwd) && normalizePath(root).length > length) {
        best = sp;
        length = normalizePath(root).length;
      }
  }
  return best;
}

export function resumeArgv(s) {
  const argv = Array.isArray(s.resume_command)
    ? s.resume_command.map(String)
    : [];
  if (programAgent(argv) !== s.cli) return [];
  if (s.cli === "codex" && !argv.includes("--no-daemon"))
    argv.splice(1, 0, "--no-daemon");
  return argv;
}
export const shellJoin = (argv) =>
  argv
    .map((a) =>
      /^[A-Za-z0-9_@%+=:,./-]+$/.test(a)
        ? a
        : "'" + String(a).replace(/'/g, "'\\''") + "'",
    )
    .join(" ");
export function parentPaths(cwd) {
  const paths = [];
  let path = normalizePath(cwd);
  while (path && !paths.includes(path)) {
    paths.push(path);
    const at = path.lastIndexOf("/");
    path = at === 0 ? "/" : at > 0 ? path.slice(0, at) : "";
  }
  return paths;
}
