export const ROLES = Object.freeze([
  "coordinator", "researcher", "scope", "document", "developer", "reviewer", "tester",
]);

function liveWorkspace(space, paneList, focus) {
  const tabs = space?.tabs ?? [];
  const tabIds = new Set(tabs.map((tab) => tab.id));
  const panes = (paneList ?? []).filter((pane) =>
    tabIds.has(pane.tab) && typeof pane.cwd === "string" && pane.cwd.startsWith("/"));
  if (!panes.length) return null;
  const focusedPane = focus?.pane ? panes.find((pane) => pane.pane === focus.pane) : null;
  if (focusedPane) return focusedPane.cwd;
  if (focus?.space === space?.id && focus?.pane === null &&
      typeof focus?.cwd === "string" && focus.cwd.startsWith("/")) return focus.cwd;
  const activeTab = tabs.find((tab) => tab.active)?.id;
  const active = activeTab ? panes.find((pane) => pane.tab === activeTab) : null;
  if (active) return active.cwd;
  const order = new Map(tabs.map((tab, index) => [tab.id, index]));
  return panes.slice().sort((a, b) => (order.get(a.tab) ?? 0) - (order.get(b.tab) ?? 0))[0].cwd;
}

export function activeTarget(spaceList, paneList = [], focus = null) {
  const space = spaceList.find((candidate) => candidate.active);
  if (!space) return null;
  const machine = space.machine ?? null;
  const workspace = liveWorkspace(space, paneList, focus) || space.folder || null;
  return Object.freeze({
    key: JSON.stringify([space.id, machine, workspace ?? ""]),
    space: space.id,
    name: space.name,
    machine,
    workspace,
  });
}

export function responseIsCurrent(request, current, generation, currentGeneration) {
  return Boolean(request && current && request.key === current.key && generation === currentGeneration);
}

export function changesFromDraft(rows, drafts) {
  const changes = {};
  for (const row of rows) {
    const draft = drafts.get(row.role);
    if (!draft) continue;
    const fields = {};
    if (draft.agentKind !== row.configured.agent.kind ||
        (draft.agentKind === "set" && draft.agent !== row.configured.agent.value)) {
      fields.agent = draft.agentKind === "inherit"
        ? { kind: "inherit" }
        : { kind: "set", value: draft.agent };
    }
    const configuredModel = row.configured.model;
    if (draft.modelKind !== configuredModel.kind ||
        (draft.modelKind === "set" && draft.model.value() !== configuredModel.value)) {
      fields.model = draft.modelKind === "set"
        ? { kind: "set", value: draft.model.value() }
        : { kind: draft.modelKind };
    }
    if (Object.keys(fields).length) changes[row.role] = fields;
  }
  return changes;
}
