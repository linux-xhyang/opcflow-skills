import { View, div } from "gpui-kit";
import { h_flex, Input, InputState, v_flex } from "gpui-base";
import { checking, exec, focused, panes, spaces, theme, window } from "herdr";
import { createBackend } from "./backend.js";
import { activeTarget, responseIsCurrent } from "./model.js";

function errorText(error) {
  return error instanceof Error ? error.message : String(error);
}

function input(state, focused) {
  const t = theme();
  return Input.new(state).h(32).px(10).rounded(7).border_1()
    .border_color(focused ? t.accent : t.input).bg(t.background).text_size(12.5).text_color(t.foreground);
}

export default class Specs extends View {
  init(_props, cx) {
    this.backend = createBackend(exec);
    this.target = activeTarget(spaces(), panes(), focused());
    this.data = null;
    this.trash = null;
    this.showTrash = false;
    this.loading = false;
    this.error = null;
    this.notice = null;
    this.generation = 0;
    this.pendingDelete = null;
    this.editor = null;
    this.editorKey = null;
    if (!checking()) this.load(cx);
  }

  currentTarget() {
    return activeTarget(spaces(), panes(), focused());
  }

  openEditor(mode, spec, target) {
    const t = target ?? this.target ?? this.currentTarget();
    this.editorKey = t?.key ?? null;
    this.editor = {
      mode,
      spec: spec ?? null,
      defaultBranch: this.data?.git_branch ?? "",
      cwd: t?.workspace ?? "",
    };
    this.name = InputState.new({ value: spec?.name ?? "", placeholder: "需求名称（可中文）" });
    this.directory = InputState.new({ value: spec?.directory ?? "", placeholder: "目录名（英文/数字）" });
    this.branch = InputState.new({ value: spec?.branch ?? (this.editor.defaultBranch) });
    this.active = spec ? false : true;
    this.name.on("change", (_event, cx) => { this.error = null; cx.notify(); });
    this.directory.on("change", (_event, cx) => { this.error = null; cx.notify(); });
    this.branch.on("change", (_event, cx) => { this.error = null; cx.notify(); });
    this.name.focus();
  }

  closeEditor(cx) {
    this.editor = null;
    this.error = null;
    cx.notify();
  }

  load(cx) {
    const target = this.currentTarget();
    const generation = ++this.generation;
    this.target = target;
    this.loading = true;
    this.error = null;
    this.notice = null;
    if (!target) {
      this.loading = false;
      this.error = "没有活动的 Herdr Space";
      cx.notify();
      return;
    }
    if (target.machine) {
      this.loading = false;
      this.error = "第一版仅支持本机 Space 的 specs 管理";
      cx.notify();
      return;
    }
    cx.spawn(async (cx) => {
      try {
        const response = await this.backend.request(target, { op: "list" });
        if (!responseIsCurrent(target, this.currentTarget(), generation, this.generation)) return;
        this.data = response;
        this.notice = null;
      } catch (error) {
        if (responseIsCurrent(target, this.currentTarget(), generation, this.generation))
          this.error = errorText(error);
      } finally {
        if (generation === this.generation) this.loading = false;
        cx.notify();
      }
    });
    cx.notify();
  }

  loadTrash(cx) {
    const target = this.currentTarget();
    const generation = this.generation;
    if (!target || target.machine) return;
    cx.spawn(async (cx) => {
      try {
        const response = await this.backend.request(target, { op: "trash" });
        if (!responseIsCurrent(target, this.currentTarget(), generation, this.generation)) return;
        this.trash = response;
      } catch (error) {
        if (responseIsCurrent(target, this.currentTarget(), generation, this.generation)) {
          this.error = errorText(error);
          this.trash = null;
        }
      }
      cx.notify();
    });
    cx.notify();
  }

  refresh(cx) {
    if (this.loading) return;
    this.data = null;
    this.trash = null;
    this.load(cx);
    if (this.showTrash) this.loadTrash(cx);
  }

  syncTarget(cx) {
    const target = this.currentTarget();
    if ((target?.key ?? null) === (this.target?.key ?? null)) return false;
    this.data = null;
    this.trash = null;
    this.pendingDelete = null;
    this.load(cx);
    return true;
  }

  toggleTrash(cx) {
    this.showTrash = !this.showTrash;
    if (this.showTrash && !this.trash) this.loadTrash(cx);
    cx.notify();
  }

  mutate(cx, request, then, target) {
    const t = target ?? this.target;
    const generation = ++this.generation;
    this.loading = true;
    this.error = null;
    this.notice = null;
    if (!t) { this.loading = false; this.error = "没有活动的 Herdr Space"; cx.notify(); return; }
    if (t.machine) { this.loading = false; this.error = "第一版仅支持本机 Space 的 specs 管理"; cx.notify(); return; }
    cx.spawn(async (cx) => {
      try {
        const response = await this.backend.request(t, request);
        if (!responseIsCurrent(t, this.currentTarget(), generation, this.generation)) return;
        then(response);
      } catch (error) {
        if (responseIsCurrent(t, this.currentTarget(), generation, this.generation))
          this.error = errorText(error);
      } finally {
        if (generation === this.generation) this.loading = false;
        cx.notify();
      }
    });
    cx.notify();
  }

  saveEditor(cx) {
    try {
      const current = this.currentTarget();
      if ((current?.key ?? null) !== (this.editorKey ?? null)) {
        throw new Error("项目已切换，请取消后重试");
      }
      const mode = this.editor.mode;
      const name = this.name.value().trim();
      const directory = this.directory.value().trim();
      const branch = this.branch.value().trim();
      if (!name) throw new Error("需求名称不能为空");
      const target = current;
      if (mode === "create") {
        if (!directory) throw new Error("目录名不能为空");
        this.mutate(cx, { op: "create", name, directory, branch, active: this.active }, (response) => {
          this.notice = `已创建 spec：${response.spec.name}`;
          this.editor = null;
          this.trash = null;
          this.showTrash = false;
          this.load(cx);
        }, target);
      } else {
        this.mutate(cx, { op: "update", directory: this.editor.spec.directory, name, branch }, (response) => {
          this.notice = `已更新 spec：${response.spec.name}`;
          this.editor = null;
          this.load(cx);
        }, target);
      }
    } catch (error) {
      this.error = errorText(error);
      cx.notify();
    }
  }

  activate(directory, target, cx) {
    this.mutate(cx, { op: "activate", directory }, () => { this.notice = `已设为 active：${directory}`; this.load(cx); }, target);
  }

  clearActive(target, cx) {
    this.mutate(cx, { op: "activate", directory: null }, () => { this.notice = "已清除 active"; this.load(cx); }, target);
  }

  refreshIndex(directory, target, cx) {
    this.mutate(cx, { op: "index", directory }, () => { this.notice = `已刷新索引：${directory}`; }, target);
  }

  samePending(op, directory, key) {
    const pending = this.pendingDelete;
    return Boolean(pending && pending.op === op && pending.directory === directory && pending.key === key);
  }

  requestDelete(directory, target, cx) {
    const key = target?.key ?? null;
    if (!this.samePending("delete", directory, key)) {
      this.pendingDelete = { op: "delete", directory, key };
      const token = this.pendingDelete;
      cx.timer.after(5000, (cx) => { if (this.pendingDelete === token) { this.pendingDelete = null; cx.notify(); } });
      cx.notify();
      return;
    }
    this.pendingDelete = null;
    this.mutate(cx, { op: "delete", directory }, () => {
      this.notice = `已移入回收站：${directory}`;
      this.trash = null;
      this.load(cx);
    }, target);
  }

  restore(directory, target, cx) {
    this.mutate(cx, { op: "restore", directory }, () => {
      this.notice = `已恢复：${directory}`;
      this.trash = null;
      this.load(cx);
    }, target);
  }

  purge(directory, target, cx) {
    const key = target?.key ?? null;
    if (!this.samePending("purge", directory, key)) {
      this.pendingDelete = { op: "purge", directory, key };
      const token = this.pendingDelete;
      cx.timer.after(5000, (cx) => { if (this.pendingDelete === token) { this.pendingDelete = null; cx.notify(); } });
      cx.notify();
      return;
    }
    this.pendingDelete = null;
    this.mutate(cx, { op: "purge", directory }, () => {
      this.notice = `已永久清理：${directory}`;
      this.trash = null;
      this.loadTrash(cx);
    }, target);
  }

  openPath(path, target, cx) {
    const machine = target?.machine ?? null;
    if (machine) { this.error = "远端 Space 暂不支持打开本地目录"; cx.notify(); return; }
    cx.spawn(async (cx) => {
      try {
        const result = await exec(window()?.platform === "macos" ? "open" : "xdg-open",
          [path], { on: null, timeout: 5000 });
        if (result.code) throw new Error(result.stderr || `退出码 ${result.code}`);
      } catch (error) {
        this.error = `打开失败：${errorText(error)}`;
      }
      cx.notify();
    });
  }

  button(id, label, action, t, { primary = false, disabled = false } = {}) {
    return div().id(id).px(8).py(4).rounded(6).text_size(11).cursor_pointer()
      .bg(primary ? t.solid : t.raised)
      .text_color(primary ? t.solid_foreground : t.foreground)
      .disabled(disabled).opacity(disabled ? 0.55 : 1)
      .hover((element) => element.opacity(disabled ? 0.55 : 0.85))
      .on_click((_event, cx) => { if (!disabled) action(cx); }).child(label);
  }

  rowAction(id, label, handler, t, danger = false) {
    return div().id(id).px(6).py(3).rounded(5).text_size(10.5)
      .text_color(danger ? t.ansi1 : t.muted).cursor_pointer()
      .hover((element) => element.bg(t.hover).text_color(t.foreground))
      .on_mouse_down("left", (_event, cx) => cx.stop_propagation())
      .on_click((_event, cx) => { cx.stop_propagation(); handler(cx); }).child(label);
  }

  specRow(spec, t, rowTarget) {
    const active = Boolean(spec.active);
    const key = rowTarget?.key ?? null;
    const deleting = this.samePending("delete", spec.directory, key);
    return h_flex().id(`spec-${spec.directory}`).flex_none().min_h(46).px(9).py(6).gap(7).rounded(7).items_center()
      .border(1).border_color(active ? t.accent : t.border).bg(active ? t.raised : t.chrome)
      .child(div().w(8).h(8).rounded_full().flex_none().bg(active ? t.ansi2 : t.dim))
      .child(v_flex().flex_1().min_w(0).gap(2)
        .child(h_flex().min_w(0).gap(6).items_center()
          .child(div().truncate().text_color(t.foreground).text_size(12).child(spec.name))
          .child(div().truncate().text_size(9.5).text_color(t.dim).child(spec.directory))
          .when(active, (element) => element.child(div().px(4).py(1).rounded(3).text_size(9).bg(t.selected).text_color(t.foreground).child("active"))))
        .child(div().truncate().text_size(10.5).text_color(t.dim).child(spec.branch ? `分支 ${spec.branch}` : "分支未设置")))
      .child(h_flex().flex_none().gap(2).items_center()
        .child(active ? this.rowAction(`spec-clear-${spec.directory}`, "清除", (cx) => this.clearActive(rowTarget, cx), t)
                      : this.rowAction(`spec-activate-${spec.directory}`, "激活", (cx) => this.activate(spec.directory, rowTarget, cx), t))
        .child(this.rowAction(`spec-edit-${spec.directory}`, "编辑", (cx) => { this.openEditor("edit", spec, rowTarget); cx.notify(); }, t))
        .child(this.rowAction(`spec-index-${spec.directory}`, "索引", (cx) => this.refreshIndex(spec.directory, rowTarget, cx), t))
        .child(this.rowAction(`spec-open-index-${spec.directory}`, "打开索引", (cx) => this.openPath(spec.index_path, rowTarget, cx), t))
        .child(this.rowAction(`spec-open-dir-${spec.directory}`, "目录", (cx) => this.openPath(spec.path, rowTarget, cx), t))
        .child(this.rowAction(`spec-delete-${spec.directory}`, deleting ? "确认删除" : "删除", (cx) => this.requestDelete(spec.directory, rowTarget, cx), t, true)));
  }

  trashRow(item, t, rowTarget) {
    const key = rowTarget?.key ?? null;
    const purging = this.samePending("purge", item.directory, key);
    return h_flex().id(`trash-${item.directory}`).flex_none().min_h(42).px(9).py(5).gap(7).rounded(7).items_center().bg(t.chrome)
      .child(v_flex().flex_1().min_w(0).gap(2)
        .child(h_flex().min_w(0).gap(6).items_center()
          .child(div().truncate().text_size(12).text_color(t.foreground).child(item.name))
          .child(div().truncate().text_size(9.5).text_color(t.dim).child(item.directory)))
        .child(div().truncate().text_size(10.5).text_color(t.dim).child(item.branch ? `分支 ${item.branch}` : "分支未设置")))
      .child(h_flex().flex_none().gap(2).items_center()
        .child(this.rowAction(`trash-restore-${item.directory}`, "恢复", (cx) => this.restore(item.directory, rowTarget, cx), t))
        .child(this.rowAction(`trash-purge-${item.directory}`, purging ? "确认清理" : "清理", (cx) => this.purge(item.directory, rowTarget, cx), t, true)));
  }

  renderManager(cx) {
    const t = theme();
    this.syncTarget(cx);
    const rowTarget = this.target;
    const specs = this.data?.specs ?? [];
    const trash = this.trash?.items ?? [];
    return v_flex().id("specs").size_full().min_h(0).bg(t.surface).text_color(t.foreground).text_size(12)
      .child(h_flex().h(42).px(10).gap(6).items_center().border_b(1).border_color(t.border)
        .child(div().font_semibold().child("Specs"))
        .child(div().id("specs-target").flex_1().min_w(0).text_size(10).text_color(t.dim).truncate()
          .child(this.target ? (this.target.workspace ?? "无 CLI 目录") : "无活动 Space"))
        .child(this.button("specs-trash", this.showTrash ? "返回列表" : "回收站", (cx) => this.toggleTrash(cx), t))
        .child(this.button("specs-refresh", "刷新", (cx) => this.refresh(cx), t))
        .child(this.button("specs-add", "+ 新建", (cx) => { this.openEditor("create", null, rowTarget); cx.notify(); }, t, { primary: true })))
      .child(v_flex().flex_1().min_h(420).overflow_y_scrollbar().p(6).gap(2)
        .when(this.showTrash, (element) => element
          .when(trash.length === 0, (list) => list.child(div().px(8).py(12).text_color(t.dim).text_size(11.5).child("回收站为空")))
          .children(trash.map((item) => this.trashRow(item, t, rowTarget))))
        .when(!this.showTrash, (element) => element
          .when(specs.length === 0, (list) => list.child(div().px(8).py(12).text_color(t.dim).text_size(11.5)
            .child(this.data ? "还没有 spec；点击「+ 新建」" : "读取 specs…")))
          .children(specs.map((spec) => this.specRow(spec, t, rowTarget)))))
      .child(h_flex().min_h(36).px(10).py(6).gap(7).items_center().border_t(1).border_color(t.border)
        .child(div().id("specs-footer").flex_1().min_w(0).truncate().text_size(10)
          .text_color(this.error ? t.ansi1 : this.notice ? t.ansi2 : t.dim)
          .child(this.error || this.notice || (this.target?.workspace ?? "等待读取"))));
  }

  renderEditor(cx) {
    const t = theme();
    const label = (text) => div().pt(8).pb(4).text_size(11).text_color(t.dim).child(text);
    const mode = this.editor.mode;
    return v_flex().id("spec-editor").size_full().min_h(0).p(18).gap(2).bg(t.popover).text_color(t.foreground)
      .child(h_flex().items_center()
        .child(div().flex_1().text_size(15).font_semibold().child(mode === "create" ? "新建 spec" : "编辑 spec"))
        .child(div().text_size(11).text_color(t.dim).child("Esc 关闭")))
      .child(label("需求名称"))
      .child(input(this.name, true))
      .when(mode === "create", (element) => element
        .child(label("目录名（英文/数字，不能与保留项冲突）"))
        .child(input(this.directory, false)))
      .child(label("目标分支（可留空）"))
      .child(input(this.branch, false))
      .child(label("当前目录（CLI cwd）"))
      .child(div().id("spec-folder").px(10).py(8).rounded(7).bg(t.raised).text_size(11.5).text_color(t.muted)
        .child(this.editor.cwd || "（未定位 CLI 目录）"))
      .when(mode === "create", (element) => element.child(h_flex().pt(4).gap(6).items_center()
        .child(div().id("spec-active-toggle").px(10).py(5).rounded(6).text_size(11).cursor_pointer()
          .bg(this.active ? t.selected : t.raised).text_color(this.active ? t.foreground : t.muted)
          .hover((item) => item.bg(t.hover).text_color(t.foreground))
          .on_click((_event, cx) => { this.active = !this.active; cx.notify(); }).child(this.active ? "✓ 设为 active" : "不设为 active"))))
      .when(Boolean(this.error), (element) => element.child(div().pt(6).text_size(11.5).text_color(t.ansi1).child(this.error)))
      .child(h_flex().pt(14).gap(8).items_center()
        .child(div().flex_1())
        .child(this.button("spec-editor-cancel", "取消", (cx) => this.closeEditor(cx), t))
        .child(this.button("spec-editor-save", "保存", (cx) => this.saveEditor(cx), t, { primary: true })));
  }

  render(cx) {
    return this.editor ? this.renderEditor(cx) : this.renderManager(cx);
  }
}
