// 工作流编辑页：按键步骤：点一下框，按什么记什么
"use strict";

// 按键步骤：点一下框，按什么就记什么（和设置里录快捷键一样）。存的还是 ctrl+v 这种写法，显示成 Ctrl + V
const KEY_CHIPS = ["enter", "esc", "tab", "backspace", "ctrl+v", "ctrl+a", "ctrl+c", "space"];
const KEY_CODES = {
  ...KEY_CODE_NAMES, NumpadEnter: "enter", Escape: "esc",
  BracketLeft: "[", BracketRight: "]", Backslash: "\\", Quote: "'",
};
const KEY_LABELS = {
  ctrl: "Ctrl", shift: "Shift", alt: "Alt", cmd: IS_MAC ? "⌘" : "Win", enter: "Enter", esc: "Esc", tab: "Tab",
  backspace: "Backspace", delete: "Delete", space: "Space", home: "Home", end: "End", page_up: "PageUp", page_down: "PageDown",
  up: "↑", down: "↓", left: "←", right: "→",
};
function keyLabel(combo) {
  return (combo || "").split("+").filter(Boolean)
    .map((k) => KEY_LABELS[k] || (/^f\d+$/.test(k) ? k.toUpperCase() : k.length === 1 ? k.toUpperCase() : k)).join(" + ");
}
function keyFromEvent(e) {
  const c = e.code || "";
  if (/^Key[A-Z]$/.test(c)) return c.slice(3).toLowerCase();
  if (/^(Digit|Numpad)\d$/.test(c)) return c.slice(-1);
  if (/^F([1-9]|1[0-2])$/.test(c)) return c.toLowerCase();
  return KEY_CODES[c] || null;
}
let keyCapture = null;  // 正在录按键的那个框
function startKeyCapture(el) {
  keyCapture = el;
  el.classList.add("capturing");
  el.textContent = "请按下按键…";
  el.title = "按下要录的键或组合键";
  el.focus();
}
function stopKeyCapture() {
  if (!keyCapture) return;
  keyCapture = null;
  renderStepPane();
}
// 录按键时，键盘事件全给它：Delete、Ctrl+Z 这些不能再去删步骤、撤销
window.addEventListener("keydown", (e) => {
  if (!keyCapture) return;
  e.preventDefault();
  e.stopPropagation();
  const mods = [e.ctrlKey && "ctrl", e.shiftKey && "shift", e.altKey && "alt", e.metaKey && "cmd"].filter(Boolean);
  if (["Control", "Shift", "Alt", "Meta", "AltGraph", "OS"].includes(e.key)) {
    keyCapture.textContent = `${keyLabel(mods.join("+"))} + …`;
    return;
  }
  const name = keyFromEvent(e);
  if (!name) {
    keyCapture.textContent = "这个键录不了，换一个";
    return;
  }
  const combo = [...mods, name].join("+");
  keyCapture = null;
  mutate((sc) => (sc.steps[S.selected].combo = combo));
}, true);
document.addEventListener("focusout", (e) => {
  if (keyCapture && e.target === keyCapture) stopKeyCapture();
});
