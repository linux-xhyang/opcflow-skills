import {hc, spaces} from "herdr";
import {openFile} from "./editor-host.js";
import {createEmacsLinkHandler} from "./runtime.js";

export const handleLink = createEmacsLinkHandler({
  openFile,
  spaceFolder: (spaceId, machine) => {
    const space = spaces().find(entry => entry.id === spaceId);
    return space?.machine === machine ? space.folder : null;
  },
  terminalFolder: async (terminal, machine) => {
    if (typeof terminal !== "string" || !terminal.startsWith(`${machine}/`)) return null;
    try {
      const result = await hc(["get", terminal, "--json"]);
      if (result.code !== 0) return null;
      const payload = JSON.parse(result.stdout);
      return payload?.address === terminal && typeof payload?.foreground?.cwd === "string" &&
        payload.foreground.cwd.startsWith("/") ? payload.foreground.cwd : null;
    } catch { return null; }
  },
});
