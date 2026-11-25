// Sessions: host-scoped history and resume UI; all data operations use Rust.
import { View, div } from "gpui-kit";
import { v_flex, h_flex, Input, InputState } from "gpui-base";
import {
  theme,
  exec,
  run,
  spaces,
  panes,
  focused,
  terminals,
  checking,
  window,
  props,
} from "herdr";
import {
  CLI_META,
  APP_TO_CLI,
  sessionKey,
  contextKey,
  activeContext,
  addressMachine,
  findOpen,
  bestSpace,
  resumeArgv,
  shellJoin,
  parentPaths,
} from "./session-model.js";
import { createBackend } from "./session-backends.js";

const launches = new Map();
const uuid = () =>
  "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = Math.floor(Math.random() * 16);
    return (c === "x" ? r : (r & 3) | 8).toString(16);
  });
const time = (s) => {
  const seconds = s.updatedAt ?? s.createdAt ?? s.mtime;
  return seconds
    ? new Date(seconds * 1000).toLocaleString() +
        (s.timeKind === "created" ? " · 开始" : "")
    : "";
};

export default class Sessions extends View {
  context() {
    return activeContext(spaces(), panes());
  }
  init(_props, cx) {
    this.backend = createBackend(exec);
    this.uid = `sessions-${uuid()}`;
    this.query = InputState.new({
      placeholder: "搜索标题 / 消息 / ID · agent:codex dir:api date:<2d",
    });
    this.renameInput = InputState.new({
      placeholder: "显示名称，留空恢复原名",
    });
    this.query.on("change", (_e, cx) => this.changed(cx));
    this.query.on("submit", (_e, cx) => this.enter(cx));
    this.renameInput.on("submit", (_e, cx) => this.saveRename(cx));
    this.cli = "all";
    this.scope = "space";
    this.showArchived = false;
    this.showHidden = false;
    this.sessions = [];
    this.providers = Object.keys(CLI_META);
    this.total = 0;
    this.nextOffset = null;
    this.at = 0;
    this.loading = false;
    this.error = null;
    this.actionError = null;
    this.actionKey = null;
    this.scanGeneration = 0;
    this.focusGeneration = 0;
    this.refreshPending = false;
    this.refreshIndex = false;
    this.activeScan = null;
    this.currentKey = null;
    this.pendingDelete = null;
    this.updated = 0;
    this.rename = null;
    this.fork = null;
    this.menu = true;
    this.contextKey = contextKey(this.context());
    if (checking()) return;
    this.query.focus();
    this.refresh(cx, true);
    this.refreshCurrent(cx);
    cx.timer.every(10000, (cx) => {
      this.refresh(cx, true);
      this.refreshCurrent(cx);
    });
    if (props()?.continue) cx.spawn(async (cx) => this.continueHere(cx));
  }

  selected() {
    return this.sessions[this.at] ?? null;
  }
  changed(cx) {
    this.scanGeneration++;
    this.sessions = [];
    this.at = 0;
    this.nextOffset = null;
    this.rename = null;
    this.fork = null;
    this.pendingDelete = null;
    const generation = this.scanGeneration;
    cx.timer.after(160, (cx) => {
      if (generation === this.scanGeneration) this.refresh(cx);
    });
    cx.notify();
  }
  refresh(cx, refresh = false, append = false) {
    if (this.loading) {
      if (this.activeScan?.generation !== this.scanGeneration) {
        this.refreshPending = true;
        this.refreshIndex ||= refresh;
      }
      return;
    }
    const context = this.context();
    if (!context.id) return;
    const generation = this.scanGeneration;
    const scan = { generation, context: contextKey(context) };
    this.activeScan = scan;
    this.loading = true;
    this.error = null;
    const request = {
      op: "list",
      query: this.query.value(),
      agent: this.cli,
      roots: this.scope === "space" ? context.roots : [],
      archived: this.showArchived,
      include_hidden: this.showHidden,
      refresh,
      offset: append ? (this.nextOffset ?? 0) : 0,
      limit: 60,
    };
    cx.spawn(async (cx) => {
      try {
        const data = await this.backend.request(context, request, cx);
        if (
          this.activeScan !== scan ||
          generation !== this.scanGeneration ||
          scan.context !== contextKey(this.context())
        )
          return;
        const rows = data.sessions.map((s) => ({
          ...s,
          machine: context.machine,
        }));
        const selected = this.selected();
        const seen = new Set(append ? this.sessions.map(sessionKey) : []);
        this.sessions = append
          ? [...this.sessions, ...rows.filter((s) => !seen.has(sessionKey(s)))]
          : rows;
        this.total = data.meta.total;
        this.nextOffset = data.meta.next_offset ?? null;
        this.providers = data.providers ?? this.providers;
        this.error = (data.warnings ?? []).join("\n") || null;
        this.updated = Date.now();
        const index = selected
          ? this.sessions.findIndex(
              (s) => sessionKey(s) === sessionKey(selected),
            )
          : -1;
        this.at =
          index >= 0
            ? index
            : Math.min(this.at, Math.max(0, this.sessions.length - 1));
      } catch (e) {
        if (
          this.activeScan === scan &&
          generation === this.scanGeneration &&
          scan.context === contextKey(this.context())
        )
          this.error = String(e);
      } finally {
        if (this.activeScan !== scan) return;
        this.loading = false;
        this.activeScan = null;
        if (this.refreshPending) {
          const refresh = this.refreshIndex;
          this.refreshPending = false;
          this.refreshIndex = false;
          this.refresh(cx, refresh);
        }
        cx.notify();
      }
    });
  }

  async refreshCurrent(cx) {
    const generation = ++this.focusGeneration,
      context = this.context(),
      contextId = contextKey(context);
    const f = focused();
    let address =
      f?.terminal ?? panes().find((p) => p.pane === f?.pane)?.terminal;
    if (!address && f?.tab)
      address = panes().find((p) => p.tab === f.tab && p.terminal)?.terminal;
    let key = null;
    if (address) {
      const machine = addressMachine(address);
      if (machine === context.machine) {
        try {
          const terminal = machine
            ? address.slice(machine.length + 1)
            : address;
          const r = await exec("hc", ["get", terminal, "--json"], {
            on: machine,
            timeout: 5000,
          });
          if (r.code === 0) {
            const data = JSON.parse(r.stdout),
              labels = data.labels ?? {};
            const exe = String(data.foreground?.argv?.[0] ?? "")
              .split("/")
              .pop();
            const cli =
              labels["sessions.agent"] ??
              APP_TO_CLI[data.report?.app] ??
              APP_TO_CLI[exe];
            const id =
              labels["sessions.id"] ?? labels["herdr-mobile-relay.session"];
            if (id && cli) key = sessionKey({ machine, cli, id });
          }
        } catch {}
      }
    }
    if (
      generation !== this.focusGeneration ||
      contextId !== contextKey(this.context())
    )
      return;
    if (this.currentKey !== key) {
      this.currentKey = key;
      cx.notify();
    }
  }

  jump(t) {
    const p = panes().find((p) => p.terminal === (t.address ?? t.id));
    if (p) {
      const sp = spaces().find((s) =>
        (s.tabs ?? []).some((tab) => tab.id === p.tab),
      );
      if (sp) run("space.select", { id: sp.id });
      run("tab.select", { id: p.tab });
      run("pane.focus", { pane: p.pane });
    } else run("pane.focus", { terminal: t.address ?? t.id });
  }
  markNew(s, cx) {
    for (const delay of [150, 600, 1800])
      cx.timer.after(delay, (cx) => {
        const t = findOpen(s, terminals());
        if (!t) return;
        const address = t.address ?? t.id;
        const local = s.machine ? address.slice(s.machine.length + 1) : address;
        cx.spawn(async () => {
          await exec(
            "hc",
            ["label", local, `sessions.agent=${s.cli}`, `sessions.id=${s.id}`],
            { on: s.machine, timeout: 5000 },
          ).catch(() => {});
        });
      });
  }
  async launch(s, argv, cx, { fork = false } = {}) {
    if (!argv.length || !s.cwd) throw new Error("会话缺少恢复命令或工作目录");
    if (!fork) {
      const open = findOpen(s, terminals());
      if (open) {
        this.jump(open);
        return;
      }
    }
    const key = sessionKey(s),
      until = launches.get(key);
    if (until && until > Date.now()) return;
    launches.set(key, Date.now() + 8000);
    const context = { machine: s.machine ?? null };
    try {
      const result = await this.backend.request(
        context,
        { op: "directory", cwd: s.cwd },
        cx,
      );
      if (!result.exists) throw new Error(`目录不存在：${s.cwd}`);
      // Use the captured host and source cwd, never the newly focused host.
      const sp = bestSpace(s, spaces(), panes());
      if (sp) {
        run("space.select", { id: sp.id });
        run("tab.new", {
          space: sp.id,
          folder: s.cwd,
          argv,
          name: s.title.slice(0, 40),
        });
      } else
        run("space.new", {
          machine: s.machine ?? "",
          folder: s.cwd,
          argv,
          tab: s.title.slice(0, 40),
        });
      if (!fork) this.markNew(s, cx);
    } catch (e) {
      launches.delete(key);
      throw e;
    }
  }
  resume(s, cx) {
    if (s.archived || !s.capabilities?.resume) return;
    cx.spawn(async (cx) => {
      try {
        await this.launch(s, resumeArgv(s), cx);
      } catch (e) {
        this.actionError = String(e);
      }
      cx.notify();
    });
  }
  enter(cx) {
    if (this.rename) return this.saveRename(cx);
    if (this.fork) return this.performFork(cx);
    const s = this.selected();
    if (s) this.resume(s, cx);
  }
  continueHere(cx) {
    run("mod.open", { name: "sessions-continue" });
    cx.notify();
  }

  openFolder(s, cx) {
    if (s.machine)
      cx.spawn(async (cx) => {
        try {
          const r = await this.backend.request(
            { machine: s.machine },
            { op: "directory", cwd: s.cwd },
            cx,
          );
          if (!r.exists) throw new Error("远端目录不存在");
          const sp = bestSpace(s, spaces(), panes());
          if (sp) run("tab.new", { space: sp.id, folder: s.cwd });
          else run("space.new", { machine: s.machine, folder: s.cwd });
        } catch (e) {
          this.actionError = String(e);
        }
        cx.notify();
      });
    else
      cx.spawn(async (cx) => {
        try {
          const r = await exec(
            window()?.platform === "macos" ? "open" : "xdg-open",
            [s.cwd],
            { on: null, timeout: 5000 },
          );
          if (r.code) throw new Error(r.stderr);
        } catch (e) {
          this.actionError = String(e);
        }
        cx.notify();
      });
  }
  requestDelete(s, cx) {
    if (
      s.machine ||
      this.actionKey ||
      this.currentKey === sessionKey(s) ||
      findOpen(s, terminals()) ||
      !s.capabilities?.delete
    )
      return;
    const key = sessionKey(s);
    if (this.pendingDelete?.key !== key) {
      const pending = { key };
      this.pendingDelete = pending;
      cx.timer.after(5000, (cx) => {
        if (this.pendingDelete === pending) {
          this.pendingDelete = null;
          cx.notify();
        }
      });
      cx.notify();
      return;
    }
    this.pendingDelete = null;
    this.manageSession(s, "delete", cx);
  }
  manageSession(s, action, cx, title = "") {
    if (this.actionKey) return;
    if (
      ["delete", "archive", "unarchive"].includes(action) &&
      (s.machine ||
        findOpen(s, terminals()) ||
        this.currentKey === sessionKey(s))
    )
      return;
    const context = { ...this.context(), machine: s.machine ?? null };
    const key = sessionKey(s);
    this.actionKey = key;
    this.actionError = null;
    this.scanGeneration++;
    cx.spawn(async (cx) => {
      try {
        await this.backend.request(
          context,
          { op: "mutate", agent: s.cli, id: s.id, action, title },
          cx,
        );
        this.scanGeneration++;
        if (contextKey(context) === contextKey(this.context())) {
          this.sessions = [];
          this.at = 0;
          this.rename = null;
          this.refresh(cx, ["delete", "archive", "unarchive"].includes(action));
        }
      } catch (e) {
        this.actionError = String(e);
      } finally {
        this.actionKey = null;
        cx.notify();
      }
    });
  }
  startRename(s, cx) {
    this.rename = { session: s, context: this.context() };
    this.renameInput.set_value(s.title);
    this.renameInput.focus();
    cx.notify();
  }
  saveRename(cx) {
    if (this.rename)
      this.manageSession(
        this.rename.session,
        "rename",
        cx,
        this.renameInput.value().trim(),
      );
  }
  startFork(s, to, cx) {
    if (this.actionKey) return;
    const fork = {
      session: s,
      to,
      context: { ...this.context(), machine: s.machine ?? null },
      operationId: uuid(),
      preview: null,
      result: null,
      busy: true,
    };
    this.fork = fork;
    this.actionError = null;
    cx.spawn(async (cx) => {
      try {
        fork.preview = await this.backend.request(
          fork.context,
          { op: "fork", agent: s.cli, id: s.id, to, dry_run: true },
          cx,
        );
      } catch (e) {
        this.actionError = String(e);
      } finally {
        fork.busy = false;
        cx.notify();
      }
    });
  }
  performFork(cx) {
    const fork = this.fork;
    if (!fork || fork.busy || !fork.preview) return;
    fork.busy = true;
    cx.spawn(async (cx) => {
      try {
        fork.result ??= await this.backend.request(
          fork.context,
          {
            op: "fork",
            agent: fork.session.cli,
            id: fork.session.id,
            to: fork.to,
            dry_run: false,
            operation_id: fork.operationId,
          },
          cx,
        );
        const data = fork.result,
          raw = data.session;
        const argv = data.launch_command.map(String);
        if (argv[0] === "codex" && !argv.includes("--no-daemon"))
          argv.splice(1, 0, "--no-daemon");
        const target = {
          ...(raw ?? fork.session),
          cli: fork.to,
          machine: fork.context.machine,
          cwd: data.cwd,
          title: raw?.title ?? fork.session.title,
          id: raw?.id ?? fork.operationId,
        };
        await this.launch(target, argv, cx, { fork: true });
        this.fork = null;
        this.scanGeneration++;
        this.refresh(cx, true);
      } catch (e) {
        this.actionError = `Fork 未完成：${e}。重试沿用同一操作 ID。`;
      } finally {
        fork.busy = false;
        cx.notify();
      }
    });
  }
  copy(s, cx) {
    cx.write_to_clipboard(shellJoin(resumeArgv(s)));
  }
  onKey(e, cx) {
    const k = e.key,
      m = e.modifiers ?? {},
      s = this.selected();
    if (m.control && !m.platform && !m.alt) {
      if (k === "t" && s) this.manageSession(s, s.pinned ? "unpin" : "pin", cx);
      else if (k === "r" && s) this.startRename(s, cx);
      else if (k === "x" && s)
        this.manageSession(s, s.hidden ? "unhide" : "hide", cx);
      else if (k === "y" && s) this.copy(s, cx);
      else if (k === "s") {
        this.scope = this.scope === "space" ? "all" : "space";
        this.changed(cx);
      } else if (k === "f" && s?.capabilities?.fork?.length)
        this.startFork(s, s.capabilities.fork[0], cx);
      else if (k === "o") this.menu = !this.menu;
      else return;
    } else if (k === "down")
      this.at = Math.min(this.at + 1, Math.max(0, this.sessions.length - 1));
    else if (k === "up") this.at = Math.max(0, this.at - 1);
    else if (k === "tab") {
      const list = ["all", ...this.providers];
      this.cli =
        list[
          (list.indexOf(this.cli) + (m.shift ? -1 : 1) + list.length) %
            list.length
        ];
      this.changed(cx);
    } else return;
    cx.stop_propagation();
    cx.notify();
  }

  btn(label, t, fn, selected = false) {
    return div()
      .px(7)
      .h(24)
      .rounded(5)
      .text_size(11)
      .cursor_pointer()
      .items_center()
      .bg(selected ? t.selected : t.raised)
      .text_color(t.foreground)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        fn(cx);
      })
      .child(label);
  }
  header(t, context) {
    const change = (fn) => (cx) => {
      fn();
      this.changed(cx);
    };
    return v_flex()
      .px(12)
      .py(10)
      .gap(7)
      .child(
        h_flex()
          .gap(6)
          .items_center()
          .child(div().font_semibold().child("Sessions"))
          .child(div().flex_1())
          .child(this.btn("选择目录会话", t, (cx) => this.continueHere(cx)))
          .child(this.btn("刷新", t, (cx) => this.refresh(cx, true)))
          .child(
            this.btn(
              this.showArchived ? "返回会话" : "TRAE 归档",
              t,
              change(() => {
                this.showArchived = !this.showArchived;
                this.cli = this.showArchived ? "traex" : "all";
              }),
            ),
          )
          .child(
            this.btn(
              this.showHidden ? "含隐藏" : "显示隐藏",
              t,
              change(() => (this.showHidden = !this.showHidden)),
              this.showHidden,
            ),
          ),
      )
      .child(
        h_flex()
          .gap(6)
          .child(
            this.btn(
              `当前 Space · ${context.name}`,
              t,
              change(() => (this.scope = "space")),
              this.scope === "space",
            ),
          )
          .child(
            this.btn(
              `当前 Host · ${context.machine ?? "本机"}`,
              t,
              change(() => (this.scope = "all")),
              this.scope === "all",
            ),
          )
          .child(
            this.btn(CLI_META[this.cli] ?? "全部 CLI", t, (cx) => {
              const all = ["all", ...this.providers];
              this.cli = all[(all.indexOf(this.cli) + 1) % all.length];
              this.changed(cx);
            }),
          ),
      )
      .child(Input.new(this.query).w_full());
  }
  toolbar(t, s) {
    if (!s) return div();
    const items = [
      this.btn(s.pinned ? "取消置顶" : "置顶", t, (cx) =>
        this.manageSession(s, s.pinned ? "unpin" : "pin", cx),
      ),
      this.btn("重命名", t, (cx) => this.startRename(s, cx)),
      this.btn(s.hidden ? "取消隐藏" : "隐藏", t, (cx) =>
        this.manageSession(s, s.hidden ? "unhide" : "hide", cx),
      ),
      this.btn("复制命令", t, (cx) => this.copy(s, cx)),
    ];
    if (s.capabilities?.archive && !s.machine && !findOpen(s, terminals()))
      items.push(
        this.btn(s.archived ? "取消归档" : "归档", t, (cx) =>
          this.manageSession(s, s.archived ? "unarchive" : "archive", cx),
        ),
      );
    if (s.capabilities?.delete && !s.machine && !findOpen(s, terminals()))
      items.push(
        this.btn(
          this.pendingDelete?.key === sessionKey(s)
            ? s.cli === "traex"
              ? "确认永久删除"
              : "确认回收"
            : "删除",
          t,
          (cx) => this.requestDelete(s, cx),
        ),
      );
    return v_flex()
      .px(12)
      .gap(5)
      .child(h_flex().gap(5).children(items))
      .child(
        h_flex()
          .gap(5)
          .children(
            (s.capabilities?.fork ?? []).map((to) =>
              this.btn(`Fork → ${CLI_META[to] ?? to}`, t, (cx) =>
                this.startFork(s, to, cx),
              ),
            ),
          ),
      );
  }
  row(s, i, t) {
    const open = findOpen(s, terminals()),
      selected = i === this.at,
      current = this.currentKey === sessionKey(s);
    return h_flex()
      .h(48)
      .px(8)
      .gap(7)
      .items_center()
      .rounded(6)
      .bg(selected ? t.selected : t.surface)
      .child(
        div()
          .w(65)
          .text_size(11)
          .child(`${s.pinned ? "★ " : ""}${CLI_META[s.cli] ?? s.cli}`),
      )
      .child(
        v_flex()
          .flex_1()
          .min_w(0)
          .child(div().truncate().child(s.title))
          .child(
            div()
              .truncate()
              .text_size(10)
              .text_color(t.dim)
              .child(`${s.cwd} · ${time(s)}`),
          ),
      )
      .child(
        div()
          .text_size(10)
          .child(current ? "当前" : open ? "已打开" : ""),
      )
      .child(
        this.btn(
          s.archived || !s.capabilities?.resume
            ? "目录"
            : open
              ? "跳转"
              : "恢复",
          t,
          (cx) =>
            s.archived || !s.capabilities?.resume
              ? this.openFolder(s, cx)
              : this.resume(s, cx),
        ),
      )
      .child(
        this.btn(s.machine ? "终端" : "打开", t, (cx) =>
          this.openFolder(s, cx),
        ),
      )
      .on_click((_e, cx) => {
        this.at = i;
        this.rename = null;
        this.fork = null;
        cx.notify();
      });
  }
  render(cx) {
    const t = theme(),
      context = this.context(),
      next = contextKey(context);
    if (next !== this.contextKey) {
      this.contextKey = next;
      this.focusGeneration++;
      this.currentKey = null;
      this.error = null;
      this.updated = 0;
      this.rename = null;
      this.fork = null;
      this.changed(cx);
      this.refresh(cx, true);
      this.refreshCurrent(cx);
    }
    const start = Math.floor(this.at / 10) * 10,
      rows = this.sessions.slice(start, start + 10),
      selected = this.selected();
    const extra = [];
    if (this.error)
      extra.push(
        div().p(8).text_size(11).text_color(t.muted).child(this.error),
      );
    if (this.actionError)
      extra.push(
        div().p(8).text_size(11).text_color(t.muted).child(this.actionError),
      );
    if (this.rename)
      extra.push(
        h_flex()
          .px(12)
          .gap(6)
          .child(Input.new(this.renameInput).flex_1())
          .child(this.btn("保存名称", t, (cx) => this.saveRename(cx)))
          .child(
            this.btn("取消", t, (cx) => {
              this.rename = null;
              this.query.focus();
              cx.notify();
            }),
          ),
      );
    if (this.fork) {
      const f = this.fork,
        p = f.result ?? f.preview;
      extra.push(
        v_flex()
          .px(12)
          .gap(5)
          .child(
            div()
              .text_size(11)
              .child(
                `${f.session.cli} → ${f.to} · ${p?.mode ?? "检查中"} · ${(p?.warnings ?? []).join("; ")}`,
              ),
          )
          .child(
            div()
              .text_size(10)
              .child(p ? shellJoin(p.launch_command ?? []) : "读取 Fork 方案…"),
          )
          .child(
            h_flex()
              .gap(6)
              .child(
                this.btn(
                  f.busy
                    ? "处理中…"
                    : f.result
                      ? "重试打开 Fork"
                      : "创建并打开 Fork",
                  t,
                  (cx) => this.performFork(cx),
                ),
              )
              .child(
                this.btn("关闭方案", t, (cx) => {
                  if (!f.busy) {
                    this.fork = null;
                    cx.notify();
                  }
                }),
              ),
          ),
      );
    }
    return v_flex()
      .id(this.uid)
      .w_full()
      .min_h(0)
      .bg(t.surface)
      .text_color(t.foreground)
      .text_size(12)
      .on_key_down((e, cx) => this.onKey(e, cx))
      .child(this.header(t, context))
      .children(extra)
      .child(
        v_flex()
          .h(Math.min(480, Math.max(96, rows.length * 48 + 12)))
          .overflow_y_scrollbar()
          .p(6)
          .children(
            rows.length
              ? rows.map((s, i) => this.row(s, start + i, t))
              : [
                  div()
                    .p(8)
                    .text_color(t.dim)
                    .child(
                      this.loading
                        ? "读取会话…"
                        : this.error
                          ? "请检查目标机器上的 herdr-sessions 安装"
                          : "没有找到会话",
                    ),
                ],
          ),
      )
      .child(this.menu ? this.toolbar(t, selected) : div())
      .child(
        h_flex()
          .px(12)
          .py(8)
          .gap(6)
          .items_center()
          .child(
            div()
              .flex_1()
              .text_size(10)
              .text_color(t.dim)
              .child(
                `${this.sessions.length} / ${this.total} · ${context.machine ?? "本机"}${this.loading ? " · 读取中" : ""}`,
              ),
          )
          .child(
            this.btn("上一组", t, (cx) => {
              this.at = Math.max(0, start - 10);
              cx.notify();
            }),
          )
          .child(
            this.btn("下一组", t, (cx) => {
              this.at = Math.min(
                start + 10,
                Math.max(0, this.sessions.length - 1),
              );
              cx.notify();
            }),
          )
          .children(
            this.nextOffset != null
              ? [this.btn("加载更多", t, (cx) => this.refresh(cx, false, true))]
              : [],
          ),
      );
  }
}
