import {parseRemoteLink} from "./emacs-editor/path-policy.js";

function selectionVariants(text) {
  if (typeof text !== "string" || !text.trim() || text.length > 16384) throw new Error("请先完整选中文件路径");
  let raw = text.trim();
  for (const [left, right] of [["`", "`"], ["\"", "\""], ["'", "'"], ["(", ")"], ["（", "）"]]) {
    if (raw.startsWith(left) && raw.endsWith(right)) {raw = raw.slice(left.length, -right.length).trim(); break;}
  }
  const lines = raw.split(/\r?\n/);
  if (lines.length > 8) throw new Error("选择包含过多行；请只选中文件路径");
  if (lines.length === 1) return [parseRemoteLink({raw})];
  const parts = lines.map(line => line.trim());
  if (parts.some(part => !part)) throw new Error("路径选择包含空行；请只选中文件路径");
  return [...new Set([parts.join(""), parts.join(" ")])].map(raw => parseRemoteLink({raw}));
}

export function terminalContext(payload, terminal) {
  if (payload?.address !== terminal) throw new Error("终端目录信息与右键目标不一致");
  // Core's top-level cwd may be the launch directory, as on yun-pc/t1.
  const cwd = payload.foreground?.cwd;
  if (typeof cwd !== "string" || !cwd.startsWith("/")) throw new Error("无法确认该终端的目录；请选中绝对路径");
  return {cwd};
}

/** Source and selected text are captured by the menu before any async work.
 * Resolve against this terminal's filesystem, including symlink/.. semantics.
 * Never search another cwd or the active space for a same-named file. */
export function createSelectedPathOpener({readContext, resolvePath, openFile, confirm}) {
  return async (text, source) => {
    const captured = {...source};
    if (!captured.terminal) throw new Error("右键目标没有终端");
    const variants = selectionVariants(text);
    const cwd = variants.some(link => !link.path.startsWith("/"))
      ? (await readContext(captured.terminal)).cwd : undefined;
    const candidates = new Map();
    for (const link of variants) {
      const path = await resolvePath(link.path, {machine: captured.machine, cwd});
      if (path) candidates.set(JSON.stringify([path, link.line ?? null, link.column ?? null]), {...link, path});
    }
    if (!candidates.size) throw new Error(`选中路径在该终端目录中不存在或不可访问${cwd ? `：${cwd}` : ""}`);
    if (candidates.size !== 1) throw new Error("换行选择对应多个实际文件；请选择明确的完整路径");
    const link = candidates.values().next().value;
    if (cwd && confirm && !await confirm({...link, ...captured, cwd})) return null;
    if (!await openFile({...link, machine: captured.machine, cwd})) throw new Error("选择不是可访问的普通文件");
    return {...link, machine: captured.machine};
  };
}
