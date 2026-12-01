export const ROLES = Object.freeze([
  "coordinator", "researcher", "scope", "document", "developer", "reviewer", "tester",
]);

export function activeTarget(spaceList) {
  const space = spaceList.find((candidate) => candidate.active);
  if (!space) return null;
  return Object.freeze({
    key: JSON.stringify([space.id, space.machine ?? null, space.folder ?? ""]),
    space: space.id,
    name: space.name,
    machine: space.machine ?? null,
    workspace: space.folder || null,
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
