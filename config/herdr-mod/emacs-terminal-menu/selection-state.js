export function targetSelection(terminal, records, focus) {
  if (typeof terminal !== "string" || !terminal) return null;
  // The focused selection can be fresher than the published terminal list.
  // It is valid only for this exact target, never a different active terminal.
  const selected = focus && focus.terminal === terminal && focus.selection
    ? focus.selection : records.find(record => record.address === terminal)?.selection;
  return selected ? JSON.parse(JSON.stringify(selected)) : null;
}

export function selectionProblem(before, current) {
  if (!before || !current) return "Herdr 未收到选择；请按住 Shift 拖选完整路径，再右键打开";
  const same = before.start.row === current.start.row && before.start.col === current.start.col &&
    before.end.row === current.end.row && before.end.col === current.end.col;
  return same ? null : "选择在菜单打开后发生变化；请保持选择并重新右键";
}
