// Interactive directory session picker. Opening it never starts a terminal.
import { View, div } from "gpui-kit";
import { v_flex, h_flex, Input, InputState } from "gpui-base";
import {
  exec,
  run,
  spaces,
  panes,
  focused,
  terminals,
  checking,
  props,
  closeOverlay,
  theme,
} from "herdr";
import {
  activeContext,
  addressMachine,
  findOpen,
  bestSpace,
  resumeArgv,
  parentPaths,
  sessionKey,
  CLI_META,
} from "./session-model.js";
import { createBackend } from "./session-backends.js";

export default class Continue extends View {
  init(_props, cx) {
    this.error = null;
    this.rows = [];
    this.at = 0;
    this.total = 0;
    this.nextOffset = null;
    this.loading = false;
    this.ready = false;
    this.busy = null;
    this.generation = 0;
    this.uid = `sessions-continue-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
    this.query = InputState.new({ placeholder: "搜索会话标题 / 消息 / ID" });
    this.query.on("change", (_e, cx) => {
      if (!this.ready) {
        cx.notify();
        return;
      }
      const mine = ++this.generation;
      cx.timer.after(160, (cx) => {
        if (mine === this.generation) this.search(cx);
      });
    });
    this.query.on("submit", (_e, cx) => {
      const s = this.rows[this.at];
      if (s) this.resume(s, cx);
    });
    this.context = activeContext(spaces(), panes());
    const f = focused(),
      pane = panes().find((p) => p.pane === f?.pane),
      address = f?.terminal ?? pane?.terminal;
    this.cwd =
      address && addressMachine(address) === this.context.machine
        ? (f?.cwd ?? pane?.cwd ?? this.context.roots[0])
        : this.context.roots[0];
    this.root = this.cwd;
    this.backend = createBackend(exec);
    if (checking()) return;
    this.query.focus();
    cx.timer.after(300, () => this.query.focus());
    this.discover(cx, true);
  }

  request(root, extra = {}) {
    return {
      op: "list",
      roots: [root],
      exact_roots: true,
      latest: true,
      resumable: true,
      query: "",
      offset: 0,
      limit: 60,
      ...extra,
    };
  }
  apply(data) {
    this.rows = data.sessions.map((s) => ({
      ...s,
      machine: this.context.machine,
    }));
    this.total = data.meta.total;
    this.nextOffset = data.meta.next_offset ?? null;
    this.at = 0;
    this.error = (data.warnings ?? []).join("\n") || null;
  }
  discover(cx, refresh = false) {
    const mine = ++this.generation;
    this.ready = false;
    this.loading = true;
    this.error = null;
    cx.spawn(async (cx) => {
      try {
        if (!this.cwd) throw new Error("当前 Space 没有可用工作目录");
        const roots = parentPaths(this.cwd);
        for (let i = 0; i < roots.length; i++) {
          const data = await this.backend.request(
            this.context,
            this.request(roots[i], { refresh: refresh && i === 0 }),
            cx,
          );
          if (mine !== this.generation) return;
          if (data.meta.total > 0 || i === roots.length - 1) {
            this.root = data.meta.total > 0 ? roots[i] : this.cwd;
            this.apply(data);
            this.ready = true;
            if (this.query.value().trim()) this.search(cx);
            break;
          }
        }
      } catch (e) {
        if (mine === this.generation) {
          this.error = String(e);
          this.ready = true;
        }
      } finally {
        if (mine === this.generation) {
          this.loading = false;
          cx.notify();
        }
      }
    });
  }
  search(cx, append = false) {
    if (!this.root) {
      this.error = "当前 Space 没有可用工作目录";
      cx.notify();
      return;
    }
    const mine = ++this.generation,
      offset = append ? (this.nextOffset ?? 0) : 0;
    this.loading = true;
    this.error = null;
    cx.spawn(async (cx) => {
      try {
        const data = await this.backend.request(
          this.context,
          this.request(this.root, { query: this.query.value(), offset }),
          cx,
        );
        if (mine !== this.generation) return;
        if (append) {
          const keys = new Set(this.rows.map(sessionKey));
          this.rows.push(
            ...data.sessions
              .map((s) => ({ ...s, machine: this.context.machine }))
              .filter((s) => !keys.has(sessionKey(s))),
          );
          this.total = data.meta.total;
          this.nextOffset = data.meta.next_offset ?? null;
          this.error = (data.warnings ?? []).join("\n") || null;
        } else this.apply(data);
      } catch (e) {
        if (mine === this.generation) this.error = String(e);
      } finally {
        if (mine === this.generation) {
          this.loading = false;
          cx.notify();
        }
      }
    });
  }

  resume(s, cx) {
    if (this.busy || !s.capabilities?.resume) return;
    this.busy = sessionKey(s);
    this.error = null;
    cx.spawn(async (cx) => {
      try {
        const open = findOpen(s, terminals());
        if (open) {
          const p = panes().find(
            (p) => p.terminal === (open.address ?? open.id),
          );
          const sp = p
            ? spaces().find((s) => (s.tabs ?? []).some((t) => t.id === p.tab))
            : null;
          if (sp) run("space.select", { id: sp.id });
          if (p) {
            run("tab.select", { id: p.tab });
            run("pane.focus", { pane: p.pane });
          } else run("pane.focus", { terminal: open.address ?? open.id });
        } else {
          const result = await this.backend.request(
            this.context,
            { op: "directory", cwd: s.cwd },
            cx,
          );
          if (!result.exists) throw new Error("会话目录不存在");
          const argv = resumeArgv(s);
          if (!argv.length) throw new Error("该会话没有恢复命令");
          const sp = bestSpace(s, spaces(), panes());
          if (sp)
            run("tab.new", {
              space: sp.id,
              folder: s.cwd,
              argv,
              name: s.title.slice(0, 40),
            });
          else
            run("space.new", {
              machine: s.machine ?? "",
              folder: s.cwd,
              argv,
              tab: s.title.slice(0, 40),
            });
        }
        closeOverlay(props().overlay);
      } catch (e) {
        this.error = String(e);
      } finally {
        this.busy = null;
        cx.notify();
      }
    });
  }
  btn(label, t, fn) {
    return div()
      .px(8)
      .h(25)
      .rounded(5)
      .text_size(11)
      .bg(t.raised)
      .cursor_pointer()
      .items_center()
      .on_click((_e, cx) => {
        cx.stop_propagation();
        fn(cx);
      })
      .child(label);
  }
  onKey(e, cx) {
    if (e.key === "up") this.at = Math.max(0, this.at - 1);
    else if (e.key === "down")
      this.at = Math.min(this.at + 1, Math.max(0, this.rows.length - 1));
    else return;
    cx.stop_propagation();
    cx.notify();
  }
  render(cx) {
    const t = theme(),
      start = Math.floor(this.at / 8) * 8,
      rows = this.rows.slice(start, start + 8);
    return v_flex()
      .id(this.uid)
      .w_full()
      .min_h(0)
      .p(12)
      .gap(8)
      .bg(t.surface)
      .text_color(t.foreground)
      .text_size(12)
      .on_key_down((e, cx) => this.onKey(e, cx))
      .child(
        h_flex()
          .gap(6)
          .items_center()
          .child(div().flex_1().font_semibold().child("选择要继续的会话"))
          .child(this.btn("刷新", t, (cx) => this.discover(cx, true))),
      )
      .child(
        div()
          .text_size(11)
          .text_color(t.dim)
          .child(
            `${this.context.machine ?? "本机"} · ${this.root ?? "目录未确定"}`,
          ),
      )
      .child(Input.new(this.query).w_full())
      .children(
        this.error
          ? [div().text_size(11).text_color(t.muted).child(this.error)]
          : [],
      )
      .child(
        v_flex()
          .h(Math.min(384, Math.max(96, rows.length * 48)))
          .overflow_y_scrollbar()
          .children(
            rows.length
              ? rows.map((s, i) =>
                  h_flex()
                    .h(48)
                    .px(6)
                    .gap(6)
                    .items_center()
                    .rounded(5)
                    .bg(start + i === this.at ? t.selected : t.surface)
                    .child(
                      div()
                        .w(58)
                        .text_size(11)
                        .child(CLI_META[s.cli] ?? s.cli),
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
                            .child(s.cwd),
                        ),
                    )
                    .child(
                      this.btn(
                        findOpen(s, terminals()) ? "跳转" : "恢复",
                        t,
                        (cx) => this.resume(s, cx),
                      ),
                    )
                    .on_click((_e, cx) => {
                      this.at = start + i;
                      cx.notify();
                    }),
                )
              : [
                  div()
                    .p(8)
                    .text_color(t.dim)
                    .child(
                      this.loading
                        ? "正在读取目录会话…"
                        : this.query.value().trim()
                          ? "没有匹配的会话，请修改搜索条件"
                          : "当前目录及父目录没有可恢复会话",
                    ),
                ],
          ),
      )
      .child(
        h_flex()
          .gap(6)
          .items_center()
          .child(
            div()
              .flex_1()
              .text_size(10)
              .text_color(t.dim)
              .child(
                `${this.rows.length} / ${this.total}${this.loading ? " · 读取中" : ""} · ↑↓ 选择，Enter 恢复`,
              ),
          )
          .child(
            this.btn("上一组", t, (cx) => {
              this.at = Math.max(0, start - 8);
              cx.notify();
            }),
          )
          .child(
            this.btn("下一组", t, (cx) => {
              this.at = Math.min(start + 8, Math.max(0, this.rows.length - 1));
              cx.notify();
            }),
          )
          .children(
            this.nextOffset != null
              ? [this.btn("加载更多", t, (cx) => this.search(cx, true))]
              : [],
          ),
      );
  }
}
