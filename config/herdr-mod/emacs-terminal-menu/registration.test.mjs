import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
test("the personal layout routes terminal right-clicks to the owned menu",()=>{
  const layout=JSON.parse(readFileSync(new URL("../../herdr-layout/emacs-main.json",import.meta.url),"utf8"));
  assert.equal(layout.terminal_menu,"emacs-terminal-menu");
});
