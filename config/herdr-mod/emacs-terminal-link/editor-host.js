import {exec} from "herdr";
import {createEmacsOpener} from "./editor.js";
import {remoteTargets} from "./remote-targets.js";

export const openFile = createEmacsOpener({
  exec,
  targets: remoteTargets,
  isFile: async (path, machine) => {
    const result = await exec(machine === null ? "/bin/test" : "/usr/bin/test", ["-f", path], {on: machine, timeout: 3000});
    if (result.code !== 0 && result.code !== 1) {
      throw new Error(result.stderr?.trim() || `文件校验失败，退出码 ${result.code}`);
    }
    return result.code === 0;
  },
});
