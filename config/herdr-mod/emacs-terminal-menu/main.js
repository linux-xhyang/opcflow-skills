// Context menus (Herdr's items). Opened as a popup with
// props { tab: "pane" | "tab" | "space" | "global", target }.
// ↑/↓ move, Enter runs, Esc closes. An item is [label, command, args];
// a command "worktree" opens the worktree dialog instead.

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { run, props, closeOverlay, openOverlay, theme, keys, terminals, spaces, panes, exec, hc, checking, notify, window, focused } from "herdr";
import {openFile} from "./emacs-editor/editor-host.js";
import {assertAbsolutePath} from "./emacs-editor/editor.js";
import {createSelectedPathOpener, terminalContext} from "./selected-path.js";
import {CAPTURE_SELECTION_SCRIPT} from "./clipboard.js";
import {targetSelection, selectionProblem} from "./selection-state.js";

const OPEN_SELECTED = "emacs-selected-path";

// Where a space is now: its first terminal's live folder, else where it was made.
function place(s) {
  const tabs = new Set((s.tabs ?? []).map((c) => c.id));
  return panes().find((p) => tabs.has(p.tab) && p.cwd)?.cwd || s.folder;
}

// A space's checkout: "main" (a repo's own), "linked" (a worktree), or null.
async function checkout(folder, on) {
  const top = await exec("git", ["rev-parse", "--show-toplevel"], { cwd: folder, on });
  const common = await exec("git", ["rev-parse", "--path-format=absolute", "--git-common-dir"], { cwd: folder, on });
  if (top.code !== 0 || common.code !== 0) return null;
  return common.stdout.trim() === `${top.stdout.trim()}/.git` ? "main" : "linked";
}

function items(p, git) {
  p = p ?? {};
  const tg = p.target ?? {};
  switch (p.tab) {
    case "pane": {
      // A kept sub-agent can go back under its parent, still running.
      const all = terminals();
      const term = all.find((t) => t.address === tg.terminal);
      const parent = term?.parent && all.find((t) => t.address === term.parent);
      // Once they go to the program, Shift+right-click still opens this menu.
      const toProgram = term?.labels?.["herdr.right-click"] === "program";
      // A terminal shown outside a tab (a layout terminal block, a window) has
      // no pane to split, zoom or close: its pane is the block's id.
      const inTab = panes().some((pane) => pane.pane === tg.pane);
      return [
        ...(inTab
          ? [
              ["Rename", "pane.rename", { pane: tg.pane }],
              ["Split right", "pane.split", { direction: "right", pane: tg.pane }],
              ["Split down", "pane.split", { direction: "down", pane: tg.pane }],
              ["Zoom", "pane.zoom", { pane: tg.pane }],
            ]
          : []),
        ...(term
          ? [
              toProgram
                ? ["Use Herdr right-click menu", "terminal.right_click", { terminal: term.address, to: "menu" }]
                : ["Send right-clicks to pane", "terminal.right_click", { terminal: term.address, to: "program" }],
            ]
          : []),
        ...(parent ? [[`Send back to ${parent.name || parent.address}`, "terminal.park", { terminal: term.address }]] : []),
        ...(inTab ? [["Close pane", "pane.close", { pane: tg.pane }]] : []),
      ];
    }
    case "tab":
      return [
        ["Rename", "tab.rename", { id: tg.id }],
        ["New tab", "tab.new", { space: tg.space }],
        ["Close", "tab.close", { id: tg.id }],
      ];
    case "space":
      return [
        ["Rename", "space.rename", { id: tg.id }],
        ...(git ? [["New worktree", "worktree", { space: tg.id, action: "new" }], ["Open worktree", "worktree", { space: tg.id, action: "open" }]] : []),
        ...(git === "linked" ? [["Remove worktree", "worktree", { space: tg.id, action: "remove" }]] : []),
        ["Close", "space.close", { id: tg.id }],
      ];
    default:
      return [
        ["New space", "space.new", {}],
        ["Keybinds", "app.help", {}],
        ["Theme: graphite", "app.theme", { name: "graphite" }],
        ["Theme: ink", "app.theme", { name: "ink" }],
        ["Theme: moss", "app.theme", { name: "moss" }],
        ["Theme: atom one dark", "app.theme", { name: "atom-one-dark" }],
      ];
  }
}

function menuIcon(command, args) {
  const name = command.endsWith(".close") ? "x" : command.endsWith(".rename") ? "square-pen" : command.endsWith(".new") ? "plus" : command === "worktree" ? "git-branch" : command === "app.help" ? "terminal" : command === "app.theme" ? "settings" : command === "pane.split" ? (args?.direction === "down" ? "panel-bottom" : "panel-right") : command === "pane.zoom" ? "square" : "terminal";
  return `mods/workspace-chrome/${name}.svg`;
}

// The key bound to a command, for the hint on the right.
function shortcut(name, args) {
  // `pane.split:right` binds pane.split with { direction: "right" }.
  const value = args && Object.values(args)[0];
  const k = keys().find((b) => b.section === "global" && (b.action === name || b.action === `${name}:${value}`));
  return k ? k.keys : "";
}

export default class Menu extends View {
  init(_props, cx) {
    this.at = 0;
    this.git = null;
    this.handle = cx.focus_handle();
    const p = props();
    const address = p?.target?.terminal;
    this.source = {terminal: address, machine: address?.includes("/") ? address.split("/")[0] : null};
    this.selection = targetSelection(address, terminals(), focused());
    this.handle.focus();
    this.busy = false;
    this.pending = null;
    this.error = null;
    // Start the cwd lookup when the right-click menu opens, and retain the
    // outcome instead of consulting whatever terminal is active later.
    this.context = checking() || !address ? Promise.resolve({error: new Error("没有终端")})
      : hc(["get", address, "--json"]).then(result => {
          if (result.code !== 0) throw new Error("无法读取右键终端的目录");
          return {value: terminalContext(JSON.parse(result.stdout), address)};
        }).catch(error => ({error}));
    const space = p?.tab === "space" && spaces().find((s) => s.id === p.target?.id);
    const folder = space && place(space);
    if (folder)
      cx.spawn(async (cx) => {
        this.git = await checkout(folder, space.machine).catch(() => null);
        cx.notify();
      });
  }

  choose(i, cx) {
    const it = this.list()[i];
    if (!it) return;
    if (it[1] === OPEN_SELECTED) { this.openSelection(cx); return; }
    closeOverlay(props()?.overlay);
    if (it[1] === "worktree") openOverlay({ mod: "worktree", kind: "dialog", ...(it[2].action === "open" ? { width: 560, height: 480 } : { width: 440, height: 260 }), props: it[2] });
    else run(it[1], it[2]);
  }

  list() {
    return [["在 Emacs 打开选中路径", OPEN_SELECTED, {}], ...items(props(), this.git)];
  }

  openSelection(cx) {
    if (this.busy) return;
    const source = {...this.source};
    const selection = targetSelection(source.terminal, terminals(), focused());
    const problem = selectionProblem(this.selection, selection);
    if (problem) {
      this.error = problem;
      cx.notify(); return;
    }
    this.busy = true; this.error = null; cx.notify();
    cx.spawn(async cx => {
      try {
        if (window()?.platform !== "macos") throw new Error("当前选择读取适配器支持 macOS");
        const captured = await exec("/usr/bin/osascript", ["-l", "JavaScript", "-e", CAPTURE_SELECTION_SCRIPT, source.terminal], {on:null, timeout:7000});
        if (captured.code !== 0) throw new Error(captured.stderr.trim() || "无法读取所选文本");
        const text = JSON.parse(captured.stdout).text;
        const openSelected = createSelectedPathOpener({
          readContext: async terminal => {
            if (terminal !== source.terminal) throw new Error("终端目标已变化");
            const outcome = await this.context;
            if (outcome.error) throw outcome.error;
            return outcome.value;
          },
          resolvePath: async (path, {machine, cwd}) => {
            const result = await exec("realpath", ["-e", "--", path], {on:machine, cwd, timeout:3000});
            if (result.code === 1) return null;
            if (result.code !== 0) throw new Error(result.stderr.trim() || "无法解析选中的文件路径");
            const absolute = result.stdout.replace(/\r?\n$/, "");
            assertAbsolutePath(absolute);
            return absolute;
          },
          openFile,
          confirm: plan => new Promise(resolve => {this.pending = plan; this.confirmResult = resolve; cx.notify();}),
        });
        await openSelected(text, source);
        this.busy = false;
        closeOverlay(props()?.overlay);
      } catch (error) {
        this.busy = false; this.pending = null;
        this.error = error instanceof Error ? error.message : String(error);
        notify({title:"无法打开选中路径", body:this.error, level:"error"});
        cx.notify();
      }
    });
  }

  render(cx) {
    const t = theme();
    if (this.pending) return v_flex().id("confirm-selected-path").p(12).gap(10).bg(t.popover).text_size(12.8)
      .child(div().child("相对路径解析结果"))
      .child(div().text_color(t.dim).child(`${this.pending.terminal} · ${this.pending.cwd}`))
      .child(div().child(this.pending.path))
      .child(h_flex().gap(10)
        .child(div().p(7).rounded(5).bg(t.selected).cursor_pointer().child("打开").on_click(() => {const done=this.confirmResult; this.pending=null; done(true);}))
        .child(div().p(7).cursor_pointer().child("取消").on_click(() => {const done=this.confirmResult; this.pending=null; done(false);})));
    const list = this.list();
    return v_flex()
      .id("menu")
      .track_focus(this.handle)
      .w_full()
      .min_h(0)
      .p(5)
      .bg(t.popover)
      .text_size(12.8)
      .on_key_down((e, cx) => {
        if (e.key === "down") this.at = (this.at + 1) % list.length;
        else if (e.key === "up") this.at = (this.at + list.length - 1) % list.length;
        else if (e.key === "enter") this.choose(this.at, cx);
        else if (e.key === "escape") closeOverlay(props().overlay);
        else return;
        cx.notify();
      })
      .children(
        list.map((it, i) =>
          v_flex()
            .when(i > 0 && (it[1].endsWith(".close") || it[1] === "app.help" || (it[1] === "app.theme" && list[i - 1][1] !== "app.theme")), el => el.child(div().mx(7).my(4).h(1).bg(t.border)))
            .child(h_flex()
            .id(`mi-${i}`)
            .h(31)
            .px(8)
            .gap(9)
            .rounded(7)
            .items_center()
            .justify_between()
            .text_color(t.foreground)
            .when(i === this.at, (el) => el.bg(t.selected))
            .hover((s) => s.bg(t.hover))
            .on_click((_e, cx) => this.choose(i, cx))
            .child(svg(menuIcon(it[1], it[2])).size(14).flex_none().text_color(t.muted))
            .child(div().flex_1().child(it[0]))
            .child(div().text_size(11).text_color(t.dim).child(shortcut(it[1], it[2])))),
        ),
      ).when(!this.selection, el => el.child(div().p(8).text_color(t.dim).child("Trae 等 TUI：按住 Shift 拖选路径")))
      .when(Boolean(this.error), el => el.child(div().p(8).text_color(t.ansi1).child(this.error)));
  }
}
