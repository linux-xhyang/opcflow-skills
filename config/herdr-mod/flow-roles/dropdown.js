import { div } from "gpui-kit";
import { Popup, Select, h_flex, v_flex } from "gpui-base";

export function createDropdown(cx) {
  return { open: false, index: 0, optionsKey: null,
    triggerFocus: cx.focus_handle(), listFocus: cx.focus_handle() };
}

export function selectableIndex(options, from, step) {
  if (!options.length) return -1;
  for (let count = 0; count < options.length; count++) {
    const index = (from + step * (count + 1) + options.length) % options.length;
    if (!options[index].disabled) return index;
  }
  return -1;
}

export function renderDropdown({ id, state, options, value, label, disabled, onSelect, onOpen, theme }) {
  const initialize = () => {
    const selected = options.findIndex((option) => option.value === value && !option.disabled);
    state.index = selected >= 0 ? selected : Math.max(0, selectableIndex(options, -1, 1));
    state.optionsKey = JSON.stringify(options.map((option) => [option.value, Boolean(option.disabled)]));
  };
  const optionsKey = JSON.stringify(options.map((option) => [option.value, Boolean(option.disabled)]));
  if (state.open && state.optionsKey !== optionsKey) initialize();
  const close = () => { state.open = false; state.triggerFocus.focus(); };
  const selectCurrent = (cx) => {
    const option = options[state.index];
    if (!disabled && option && !option.disabled) onSelect(option, cx);
  };
  const trigger = h_flex().id(`${id}-trigger`).h(27).px(8).gap(5).items_center().rounded(6)
    .border_1().border_color(theme.input ?? theme.border).bg(theme.background ?? theme.surface)
    .text_color(theme.foreground).track_focus(state.triggerFocus).disabled(disabled)
    .on_click((_event, cx) => {
      if (disabled) return;
      state.open = !state.open;
      if (state.open) { initialize(); if (onOpen) onOpen(cx); }
      else state.triggerFocus.focus();
      cx.notify();
    }).child(div().flex_1().min_w(0).truncate().child(label)).child("⌄");
  const list = v_flex().id(`${id}-list`).w(300).max_h(220).overflow_y_scrollbar().p(4).gap(2)
    .track_focus(state.listFocus).bg(theme.popover ?? theme.surface).border_1().border_color(theme.border)
    .on_key_down((event, cx) => {
      if (event.key === "down" || event.key === "up") {
        const next = selectableIndex(options, state.index, event.key === "down" ? 1 : -1);
        if (next >= 0) state.index = next;
      } else if (event.key === "enter") {
        selectCurrent(cx); close();
      } else if (event.key === "escape") close();
      else return;
      cx.stop_propagation(); cx.notify();
    }).children(options.map((option, index) => h_flex().id(`${id}-option-${index}`).min_h(26).px(7).gap(6)
      .items_center().rounded(5).disabled(disabled || option.disabled)
      .bg(index === state.index ? theme.selected : theme.popover ?? theme.surface)
      .text_color(option.disabled ? theme.dim : theme.foreground)
      .on_click((_event, cx) => {
        if (disabled || option.disabled) return;
        state.index = index; onSelect(option, cx); close(); cx.notify();
      }).child(div().flex_1().min_w(0).truncate().child(option.label))
      .when(Boolean(option.note), (item) => item.child(div().text_size(9).text_color(theme.dim).child(option.note)))));
  return Select.new(id).open(state.open).track_focus(state.triggerFocus).content_focus_handle(state.listFocus)
    .on_open_change((open, cx) => { if (!disabled) {
      state.open = open;
      if (open) { initialize(); if (onOpen) onOpen(cx); }
      else state.triggerFocus.focus();
      cx.notify();
    } })
    .child(Popup.new(`${id}-popup`, trigger).anchor("bottom_left").when(state.open, (popup) => popup.content(list)));
}
