export function emacsArgv({path, line, column}) {
  const args = ["--no-wait", "--timeout=3", "--alternate-editor=/usr/bin/false", "--"];
  if (Number.isSafeInteger(line) && line > 0) {
    args.push(`+${line}${Number.isSafeInteger(column) && column > 0 ? `:${column}` : ""}`);
  }
  args.push(path);
  return args;
}

export function assertAbsolutePath(path) {
  if (typeof path !== "string" || !path.startsWith("/") || path.length > 16384 || /[\u0000-\u001f\u007f]/.test(path)) {
    throw new Error("文件路径必须是绝对路径，且不能包含无效控制字符");
  }
}

/** Both terminal links and Files use this interface. File checks run at the
 * source; the editor client always runs locally, including TRAMP requests. */
export function createEmacsOpener({exec, isFile, targets = {}}) {
  return async ({machine = null, path, line, column, cwd}) => {
    assertAbsolutePath(path);
    let editorPath = path;
    if (machine !== null) {
      const target = Object.prototype.hasOwnProperty.call(targets, machine) ? targets[machine] : null;
      if (!target) throw new Error(`未配置 ${machine} 的 TRAMP SSH 映射`);
      if (target.method !== "ssh" || !/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(target.host)) {
        throw new Error(`无效的 ${machine} TRAMP SSH 映射`);
      }
      editorPath = `/ssh:${target.host}:${path}`;
    } else if (/^\/[^/]*:/.test(path)) {
      // Quote a literal local filename that Emacs would treat as a remote name.
      editorPath = `/:${path}`;
    }
    const args = emacsArgv({path: editorPath, line, column});
    // Initial TRAMP setup can take longer than a local server request. Keep the
    // remote request within Herdr's 30-second link handler budget.
    const options = {cwd: machine === null ? cwd : undefined, on: null, timeout: machine === null ? 5000 : 25000};
    if (!await isFile(path, machine)) {
      if (machine !== null) throw new Error(`远端文件不存在或不可访问：${machine}:${path}`);
      return false;
    }
    const result = await exec("emacsclient", args, options);
    if (result.code !== 0) {
      throw new Error(`无法在现有 Emacs 中打开文件：${result.stderr?.trim() || `emacsclient 退出码 ${result.code}`}`);
    }
    return true;
  };
}
