// The current project context is the live cwd of a CLI pane in the active
// Space, never the saved Space.folder and never a repository inferred from Git.
// The workspace sent to the backend is that cwd; the backend accesses only
// `<cwd>/.herdr/specs`.
function liveWorkspace(space, paneList, focus) {
  const tabs = space?.tabs ?? [];
  const tabIds = new Set(tabs.map((tab) => tab.id));
  const host = (address) => address.includes("/") ? address.split("/")[0] : null;
  const focusedHere = focus?.space === space?.id;
  const viewedAddress = focusedHere ? (focus?.shown || focus?.terminal) : null;
  if (typeof viewedAddress === "string" && host(viewedAddress) !== (space.machine ?? null)) return null;
  // Only CLI panes that belong to the active Space's tabs (and thus its host).
  const panes = (paneList ?? []).filter((pane) =>
    tabIds.has(pane.tab) && pane.terminal !== null &&
    (typeof pane.terminal !== "string" || host(pane.terminal) === (space.machine ?? null)) &&
    typeof pane.cwd === "string" && pane.cwd.startsWith("/"));
  if (!panes.length) return null;
  if (focusedHere && focus?.shown && focus.shown !== focus.terminal)
    return panes.find((pane) => pane.terminal === focus.shown)?.cwd ?? null;
  const focusedPane = focusedHere && focus?.pane ? panes.find((pane) => pane.pane === focus.pane) : null;
  if (focusedPane) return focusedPane.cwd;
  // Overlay focus can retain its CLI address; use the matching live pane.
  if (focusedHere && viewedAddress)
    return panes.find((pane) => pane.terminal === viewedAddress)?.cwd ?? null;
  const activeTab = tabs.find((tab) => tab.active)?.id;
  const active = activeTab ? panes.find((pane) => pane.tab === activeTab) : null;
  return active?.cwd ?? null;
}

export function activeTarget(spaceList, paneList = [], focus = null) {
  const space = spaceList.find((candidate) => candidate.active);
  if (!space) return null;
  const machine = space.machine ?? null;
  const workspace = liveWorkspace(space, paneList, focus);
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
