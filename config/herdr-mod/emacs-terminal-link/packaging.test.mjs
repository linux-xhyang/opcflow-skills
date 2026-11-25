import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";

test("Files packages the same editor source within its Herdr import root", () => {
  for (const mod of ["emacs-files", "emacs-terminal-menu"]) for (const name of ["editor.js", "editor-host.js", "remote-targets.js"]) {
    assert.equal(readFileSync(new URL(`../${mod}/emacs-editor/${name}`, import.meta.url), "utf8"),
      readFileSync(new URL(name, import.meta.url), "utf8"), `Run sh sync-editor.sh after changing ${name}`);
  }
  assert.equal(readFileSync(new URL("../emacs-terminal-menu/emacs-editor/path-policy.js", import.meta.url), "utf8"),
    readFileSync(new URL("path-policy.js", import.meta.url), "utf8"));
});
