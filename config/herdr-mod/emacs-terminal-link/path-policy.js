import {assertAbsolutePath} from "./editor.js";

const TEXT_FILE = /\.(?:c|cc|cpp|cxx|h|hh|hpp|hxx|m|mm|rs|go|py|js|jsx|ts|tsx|java|kt|kts|cs|swift|el|lisp|clj|sh|bash|zsh|fish|shader|vert|frag|comp|glsl|wgsl|hlsl|md|markdown|txt|log|json|yaml|yml|toml|xml|csv|cmake)$/i;
const BUILD_FILE = /\/(?:Makefile|Dockerfile|Justfile)$/i;
export const isTextPath = path => typeof path === "string" && (TEXT_FILE.test(path) || BUILD_FILE.test(path));

function normalize(path) {
  assertAbsolutePath(path);
  const parts = [];
  for (const part of path.split("/")) {
    if (part === "..") parts.pop();
    else if (part && part !== ".") parts.push(part);
  }
  return `/${parts.join("/")}`;
}

/** Parse remote text links without consulting the local filesystem.
 * Unlike the Markdown snapshot policy, code editing permits parent folders. */
export function parseRemoteLink(link) {
  const raw = link?.raw;
  if (typeof raw !== "string" || !raw || raw.length > 16384 || /[\u0000-\u001f\u007f\\]/.test(raw)) {
    throw new Error("无效的远端文件链接");
  }
  if (/^file:/i.test(raw)) {
    let uri;
    try { uri = new URL(raw); } catch { throw new Error("无效的 file URI"); }
    if (uri.username || uri.password || uri.port || uri.search || uri.hash ||
        (uri.hostname && uri.hostname.toLowerCase() !== "localhost") || /%(?:00|2f|5c)/i.test(raw)) {
      throw new Error("不支持的 file URI");
    }
    let path;
    try { path = decodeURIComponent(uri.pathname); } catch { throw new Error("无效的 URI 编码"); }
    assertAbsolutePath(path);
    return {path, line: undefined, column: undefined};
  }
  let path = raw;
  let bare = raw.replace(/[.。．)）]+$/u, "");
  if (raw !== bare && ((raw.endsWith(")") && bare.startsWith("(")) ||
      (raw.endsWith("）") && bare.startsWith("（")))) bare = bare.slice(1);
  // Strip surrounding punctuation only when the result is a recognized file.
  const location = /(?::([0-9]+)(?::([0-9]+)|-[0-9]+)?|#L([0-9]+)(?:-L?[0-9]+)?)$/;
  if (isTextPath(bare.replace(location, ""))) path = bare;
  const suffix = location.exec(path);
  let line, column;
  if (suffix) {
    path = path.slice(0, suffix.index);
    line = Number(suffix[1] || suffix[3]);
    column = suffix[2] ? Number(suffix[2]) : undefined;
  }
  if (/^[A-Za-z][A-Za-z0-9+.-]*:/.test(path)) throw new Error("不支持的文件链接协议");
  const validLine = Number.isSafeInteger(link.line) && link.line > 0;
  if (validLine) { line = link.line; column = link.column; }
  return {path, line, column};
}

export function resolveRemotePath(path, cwd) {
  if (path.startsWith("/")) return normalize(path);
  assertAbsolutePath(cwd);
  return normalize(`${cwd}/${path}`);
}
