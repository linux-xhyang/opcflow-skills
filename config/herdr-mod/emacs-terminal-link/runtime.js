import {createEmacsOpener} from "./editor.js";
import {isTextPath, parseRemoteLink, resolveRemotePath} from "./path-policy.js";
export {emacsArgv} from "./editor.js";

export function isLocalTextLink(click) {
  const path = click?.link?.path;
  return click?.link?.kind === "file" && (click.source?.machine ?? null) === null &&
    typeof path === "string" && path.startsWith("/") && isTextPath(path);
}

export function createEmacsLinkHandler({openFile, terminalFolder = async () => null, spaceFolder = () => null}) {
  return async click => {
    if (click?.link?.kind !== "file") return "pass";
    const source = {...click.source}, link = {...click.link};
    const machine = source.machine ?? null;
    if (machine === null) {
      if (!isLocalTextLink(click)) return "pass";
      return await openFile({...link, machine, cwd: source.cwd ?? undefined}) ? "handled" : "pass";
    }
    const parsed = parseRemoteLink(link);
    if (!isTextPath(parsed.path)) return "pass";
    // Capture the same-space fallback before the first await.
    const spaceCwd = spaceFolder(source.space, machine);
    let cwd = source.cwd;
    if (!parsed.path.startsWith("/")) {
      cwd = await terminalFolder(source.terminal, machine) || cwd || spaceCwd;
    }
    const path = resolveRemotePath(parsed.path, cwd);
    await openFile({...parsed, path, machine});
    return "handled";
  };
}

// Kept for existing local consumers and tests.
export function createLocalEmacsHandler({exec, isFile}) {
  const handler = createEmacsLinkHandler({openFile: createEmacsOpener({exec, isFile})});
  return click => (click?.source?.machine ?? null) === null ? handler(click) : Promise.resolve("pass");
}
