import { View, div } from "gpui-kit";
import { h_flex, Input, InputState, v_flex } from "gpui-base";
import { checking, exec, focused, notify, panes, spaces, theme } from "herdr";
import { createBackend } from "./backend.js";
import { ROLES, activeTarget, changesFromDraft, responseIsCurrent } from "./model.js";
import { createDropdown, renderDropdown } from "./dropdown.js";

const LABELS = Object.freeze({
  coordinator: "Coordinator", researcher: "Researcher", scope: "Scope",
  document: "Document", developer: "Developer", reviewer: "Reviewer", tester: "Tester",
});
const SOURCE = Object.freeze({
  project: "项目", "global-role": "全局角色", "global-default": "全局默认",
  "agent-default": "Agent 默认", "cli-default": "CLI 默认",
});

function errorText(error) {
  return error instanceof Error ? error.message : String(error);
}

export default class FlowRoles extends View {
  init(_props, cx) {
    this.backend = createBackend(exec);
    this.scope = "project";
    this.target = activeTarget(spaces(), panes(), focused());
    this.data = null;
    this.baseData = null;
    this.drafts = new Map();
    this.loading = false;
    this.saving = false;
    this.error = null;
    this.notice = null;
    this.generation = 0;
    this.draftVersion = 0;
    this.previewVersion = -1;
    this.saveRevision = null;
    this.saveAfterPreview = false;
    this.scopeSelect = createDropdown(cx);
    this.catalogs = new Map();
    this.catalogPending = new Map();
    if (!checking()) this.load(cx);
  }

  currentTarget() {
    return activeTarget(spaces(), panes(), focused());
  }

  resetDrafts(cx, intents = null) {
    this.drafts = new Map();
    for (const row of this.baseData?.roles ?? []) {
      const configured = row.configured;
      const intent = intents?.[row.role] ?? {};
      const agentEdit = intent.agent;
      const modelEdit = intent.model;
      const agentKind = agentEdit?.kind ?? configured.agent.kind;
      const modelKind = modelEdit?.kind ?? configured.model.kind;
      const model = InputState.new({
        value: modelKind === "set" ? (modelEdit?.value ?? configured.model.value ?? "") : "",
        placeholder: "模型名称",
      });
      const draft = {
        agentKind,
        agent: agentKind === "set" ? (agentEdit?.value ?? configured.agent.value ?? row.agent) : row.agent,
        modelKind,
        model,
        acceptedModelValue: model.value(),
        revertingModelValue: null,
        modelCustom: false,
        agentSelect: createDropdown(cx),
        modelSelect: createDropdown(cx),
      };
      model.on("change", (_event, cx) => {
        if (draft.revertingModelValue !== null) {
          if (model.value() === draft.revertingModelValue) {
            draft.revertingModelValue = null;
            cx.notify();
            return;
          }
          draft.revertingModelValue = null;
        }
        if (!this.canEditDraft(row.role, draft)) {
          if (model.value() !== draft.acceptedModelValue) {
            draft.revertingModelValue = draft.acceptedModelValue;
            model.set_value(draft.acceptedModelValue);
          }
          cx.notify();
          return;
        }
        draft.acceptedModelValue = model.value();
        draft.modelKind = "set";
        draft.modelCustom = true;
        this.changed(cx);
      });
      this.drafts.set(row.role, draft);
    }
    const dirty = Boolean(intents && Object.keys(changesFromDraft(this.baseData?.roles ?? [], this.drafts)).length);
    this.draftVersion = dirty ? 1 : 0;
    this.previewVersion = dirty ? -1 : 0;
    if (cx) cx.notify();
  }

  editIntents() {
    return this.baseData ? changesFromDraft(this.baseData.roles, this.drafts) : {};
  }

  canEditDraft(role, draft) {
    return !this.saving && this.drafts.get(role) === draft;
  }

  changed(cx) {
    this.draftVersion++;
    this.previewVersion = -1;
    this.error = null;
    this.notice = null;
    cx.notify();
  }

  load(cx, intents = null) {
    const target = this.currentTarget();
    const scope = this.scope;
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
    cx.spawn(async (cx) => {
      try {
        const response = await this.backend.request(target, { op: "read", scope });
        if (!responseIsCurrent(target, this.currentTarget(), generation, this.generation)) return;
        this.data = response;
        this.baseData = response;
        this.saveRevision = response.revision;
        this.resetDrafts(cx, intents);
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

  requestPreview(cx) {
    if (!this.data || this.loading || this.saving) return;
    const target = this.target;
    const scope = this.scope;
    const generation = this.generation;
    const version = this.draftVersion;
    const changes = changesFromDraft(this.baseData.roles, this.drafts);
    this.loading = true;
    this.error = null;
    cx.spawn(async (cx) => {
      try {
        const response = await this.backend.request(target, {
          op: "preview", scope, changes,
        });
        if (!responseIsCurrent(target, this.currentTarget(), generation, this.generation) || version !== this.draftVersion) return;
        this.data = response;
        this.saveRevision = response.revision;
        this.previewVersion = version;
        this.notice = "预览已更新；确认后保存";
        if (this.saveAfterPreview) {
          this.saveAfterPreview = false;
          this.performSave(cx);
        }
      } catch (error) {
        this.saveAfterPreview = false;
        if (responseIsCurrent(target, this.currentTarget(), generation, this.generation))
          this.error = errorText(error);
      } finally {
        if (generation === this.generation) this.loading = false;
        cx.notify();
      }
    });
    cx.notify();
  }

  save(cx) {
    if (!this.data || this.saving || this.loading) return;
    const changes = changesFromDraft(this.baseData.roles, this.drafts);
    if (!Object.keys(changes).length) return;
    if (this.previewVersion !== this.draftVersion) {
      this.saveAfterPreview = true;
      this.requestPreview(cx);
      return;
    }
    this.performSave(cx);
  }

  performSave(cx) {
    const changes = changesFromDraft(this.baseData.roles, this.drafts);
    if (!Object.keys(changes).length) return;
    const target = this.target;
    const scope = this.scope;
    const generation = this.generation;
    const version = this.draftVersion;
    const revision = this.saveRevision;
    this.saving = true;
    this.error = null;
    cx.spawn(async (cx) => {
      try {
        const response = await this.backend.request(target, {
          op: "save", scope, changes, revision,
        });
        if (!responseIsCurrent(target, this.currentTarget(), generation, this.generation) || version !== this.draftVersion) return;
        this.data = response;
        this.baseData = response;
        this.saveRevision = response.revision;
        this.resetDrafts(cx);
        this.notice = `已保存并回读：${response.target.path}`;
        notify({ title: "角色配置已保存", body: response.target.path, level: "success" });
      } catch (error) {
        if (responseIsCurrent(target, this.currentTarget(), generation, this.generation))
          this.error = errorText(error);
      } finally {
        if (generation === this.generation) this.saving = false;
        cx.notify();
      }
    });
    cx.notify();
  }

  button(id, label, selected, action, t, primary = false, disabled = false) {
    return div().id(id).px(7).h(25).rounded(5).text_size(10.5).items_center().cursor_pointer()
      .bg(primary ? t.solid : selected ? t.selected : t.raised)
      .text_color(disabled ? t.dim : primary ? t.solid_foreground : t.foreground)
      .disabled(disabled)
      .opacity(disabled ? 0.55 : 1)
      .hover((element) => element.opacity(disabled ? 0.55 : 0.84))
      .on_click((_event, cx) => { if (!disabled) action(cx); }).child(label);
  }

  refresh(cx) {
    if (this.saving) return;
    const sameTarget = (this.currentTarget()?.key ?? null) === (this.target?.key ?? null);
    const sameScope = this.data?.scope === this.scope && this.baseData?.scope === this.scope;
    this.catalogs.clear(); this.catalogPending.clear();
    this.load(cx, sameTarget && sameScope ? this.editIntents() : null);
  }

  clearForTransition() {
    this.data = null;
    this.baseData = null;
    this.drafts.clear();
    this.catalogs.clear();
    this.catalogPending.clear();
    this.loading = false;
    this.saving = false;
    this.saveRevision = null;
    this.saveAfterPreview = false;
    this.previewVersion = -1;
    this.draftVersion = 0;
    this.error = null;
    this.notice = null;
  }

  setScope(scope, cx) {
    if (scope === this.scope) return;
    this.scope = scope;
    this.clearForTransition();
    this.load(cx);
  }

  selectedAgent(row, draft) {
    return draft.agentKind === "set" ? draft.agent : row.upper_agent;
  }

  ensureCatalog(agent, cx) {
    if (!agent || this.catalogs.has(agent) || this.catalogPending.has(agent) || !this.backend.catalog) return;
    const target = this.target, generation = this.generation, token = {};
    this.catalogPending.set(agent, token);
    cx.spawn(async (cx) => {
      try {
        const catalog = await this.backend.catalog(target, agent);
        if (this.catalogPending.get(agent) !== token || generation !== this.generation ||
            !responseIsCurrent(target, this.currentTarget(), generation, this.generation)) return;
        this.catalogs.set(agent, catalog);
      } catch (error) {
        if (this.catalogPending.get(agent) === token && generation === this.generation)
          this.catalogs.set(agent, { agent, status: "unavailable", source: "Catalog request", freshness: null,
            complete: false, message: errorText(error), models: [] });
      } finally {
        if (this.catalogPending.get(agent) === token) this.catalogPending.delete(agent);
        cx.notify();
      }
    });
  }

  setAgent(row, draft, option, cx) {
    if (!this.canEditDraft(row.role, draft)) return;
    const previousAgent = this.selectedAgent(row, draft);
    const agentKind = option.value === "__inherit" ? "inherit" : "set";
    const agent = agentKind === "inherit" ? row.upper_agent : option.value;
    if (agentKind === draft.agentKind && agent === previousAgent) return;
    draft.agentKind = agentKind;
    draft.agent = agent;
    // A tool switch never carries a model choice across CLIs.
    if (agent !== previousAgent) {
      draft.modelKind = "inherit";
      draft.modelCustom = false;
      draft.acceptedModelValue = "";
      draft.revertingModelValue = "";
      draft.model.set_value("");
    }
    this.ensureCatalog(agent, cx);
    this.changed(cx);
  }

  modelOptions(row, draft) {
    const agent = this.selectedAgent(row, draft);
    const catalog = this.catalogs.get(agent);
    const previewed = this.previewVersion === this.draftVersion && this.data?.roles?.find((item) => item.role === row.role);
    const previewRow = previewed && this.data.roles.find((item) => item.role === row.role);
    const inherited = agent === row.upper_agent
      ? (row.upper_model ?? "CLI 默认")
      : previewRow?.agent === agent && draft.modelKind === "inherit"
        ? (previewRow.model ?? "CLI 默认")
        : `${agent} 默认（待预览）`;
    const options = [
      { value: "__inherit", label: `继承 · ${inherited}` },
      { value: "__native", label: "CLI 默认" },
    ];
    const known = new Set();
    for (const item of catalog?.models ?? []) {
      if (item.selectable) { known.add(item.value); options.push({ value: `model:${item.value}`, label: item.label, note: item.kind === "alias" ? "alias" : null }); }
      else options.push({ value: `display:${item.label}`, label: item.label, note: "无 CLI selector", disabled: true });
    }
    const current = draft.model.value();
    if (draft.modelKind === "set" && current && !known.has(current))
      options.push({ value: `model:${current}`, label: current, note: "当前自定义值" });
    options.push({ value: "__custom", label: "自定义…" });
    return options;
  }

  setModel(row, draft, option, cx) {
    if (!this.canEditDraft(row.role, draft)) return;
    if (option.value === "__inherit") { draft.modelKind = "inherit"; draft.modelCustom = false; }
    else if (option.value === "__native") { draft.modelKind = "native"; draft.modelCustom = false; }
    else if (option.value === "__custom") { draft.modelKind = "set"; draft.modelCustom = true; }
    else if (option.value.startsWith("model:")) {
      const value = option.value.slice(6);
      draft.modelKind = "set"; draft.modelCustom = false;
      draft.acceptedModelValue = value; draft.revertingModelValue = value; draft.model.set_value(value);
    }
    this.changed(cx);
  }

  roleRow(row, t) {
    const draft = this.drafts.get(row.role);
    if (!draft) return div();
    const agent = this.selectedAgent(row, draft);
    const catalog = this.catalogs.get(agent);
    const agentOptions = [{ value: "__inherit", label: `继承 · ${row.upper_agent}` },
      ...this.data.agents.map((alias) => ({ value: alias, label: alias }))];
    const modelOptions = this.modelOptions(row, draft);
    const modelValue = draft.modelKind === "inherit" ? "__inherit" : draft.modelKind === "native" ? "__native" :
      draft.modelCustom ? "__custom" : `model:${draft.model.value()}`;
    const modelLabel = modelOptions.find((option) => option.value === modelValue)?.label ?? (draft.model.value() || "自定义…");
    const catalogText = catalog ? `${catalog.source} · ${catalog.status}${catalog.freshness ? ` · ${catalog.freshness}` : ""}` : "打开模型选择以读取列表";
    const agentControl = v_flex().w(220).max_w_full().gap(2)
      .child(div().text_size(9.5).text_color(t.dim).child("Agent"))
      .child(renderDropdown({ id: `role-${row.role}-agent`, state: draft.agentSelect, options: agentOptions,
        value: draft.agentKind === "inherit" ? "__inherit" : draft.agent,
        label: draft.agentKind === "inherit" ? `继承 · ${row.upper_agent}` : draft.agent,
        disabled: this.saving, onSelect: (option, cx) => this.setAgent(row, draft, option, cx), theme: t }));
    const modelControl = v_flex().flex_1().min_w(220).gap(2)
      .child(div().text_size(9.5).text_color(t.dim).truncate().child(`Model · ${catalogText}${catalog?.complete ? "" : " · 列表可能不完整，可用自定义"}`))
      .child(renderDropdown({ id: `role-${row.role}-model`, state: draft.modelSelect, options: modelOptions,
        value: modelValue, label: modelLabel, disabled: this.saving,
        onOpen: (cx) => this.ensureCatalog(agent, cx),
        onSelect: (option, cx) => this.setModel(row, draft, option, cx), theme: t }))
      .when(draft.modelCustom, (container) => container.child(
        Input.new(draft.model).id(`role-${row.role}-model-custom`).w_full().h(27).text_size(10.5).disabled(this.saving)));
    return v_flex().px(9).py(7).gap(5).border_b(1).border_color(t.border)
      .child(h_flex().gap(7).items_center()
        .child(div().w(92).font_semibold().text_size(11).child(LABELS[row.role]))
        .child(div().w(150).truncate().text_size(10.5).child(`${row.agent} · ${SOURCE[row.agent_source] ?? row.agent_source}`))
        .child(div().flex_1().min_w(100).truncate().text_size(10.5).child(`${row.model ?? "CLI 默认"} · ${SOURCE[row.model_source] ?? row.model_source}`)))
      .child(h_flex().gap(6).pl(12).min_w(0).items_start().flex_wrap().child(agentControl).child(modelControl));
  }

  syncTarget(cx) {
    const target = this.currentTarget();
    if ((target?.key ?? null) === (this.target?.key ?? null)) return false;
    this.clearForTransition();
    this.load(cx);
    return true;
  }

  render(cx) {
    const t = theme();
    this.syncTarget(cx);
    const target = this.currentTarget();
    const dirty = Boolean(this.baseData && Object.keys(changesFromDraft(this.baseData.roles, this.drafts)).length);
    const canSave = dirty && !this.loading && !this.saving;
    return v_flex().size_full().min_h(0).bg(t.surface).text_color(t.foreground).text_size(12)
      .child(h_flex().h(42).px(10).gap(6).items_center().border_b(1).border_color(t.border)
        .child(div().font_semibold().child("Flow roles"))
        .child(div().id("roles-target").flex_1().min_w(0).text_size(10).text_color(t.dim).truncate()
          .child(target ? `${target.machine ?? "本机"} · ${target.workspace ?? "无 workspace"}` : "无活动 Space"))
        .child(renderDropdown({ id: "scope", state: this.scopeSelect,
          options: [{ value: "project", label: "项目配置" }, { value: "global", label: "全局配置" }],
          value: this.scope, label: this.scope === "project" ? "项目配置" : "全局配置", disabled: false,
          onSelect: (option, cx) => this.setScope(option.value, cx), theme: t }))
        .child(this.button("roles-refresh", "刷新", false, (cx) => this.refresh(cx), t)))
      .child(h_flex().px(9).py(5).gap(7).text_size(9.5).text_color(t.dim).border_b(1).border_color(t.border)
        .child(div().w(92).child("角色"))
        .child(div().w(150).child("生效 Agent / 来源"))
        .child(div().flex_1().child("生效 Model / 来源"))
        .child(div().child("仅保存 agent / model")))
      .child(v_flex().flex_1().min_h(420).overflow_y_scrollbar()
        .when(Boolean(this.data), (element) => element.children(ROLES.map((role) => this.roleRow(this.data.roles.find((row) => row.role === role), t))))
        .when(!this.data, (element) => element.child(div().p(12).text_color(t.dim).child(this.loading ? "读取角色配置…" : "暂无配置"))))
      .child(h_flex().min_h(38).px(10).py(6).gap(7).items_center().border_t(1).border_color(t.border)
        .child(div().id("roles-footer-status").flex_1().min_w(0).truncate().text_size(10).text_color(this.error ? t.ansi1 : this.notice ? t.ansi2 : t.dim)
          .child(this.error || this.notice || (this.data ? `${this.data.target.path}${this.data.target.symlink ? ` → ${this.data.target.canonical_path}` : ""}` : "读取目标 Space 配置")))
        .child(this.button("roles-preview", this.loading ? "预览中…" : "预览", false, (cx) => this.requestPreview(cx), t))
        .child(this.button("roles-save", this.saving ? "保存中…" : "保存", canSave, (cx) => this.save(cx), t, canSave, !canSave)));
  }
}
