// 工作流编辑页：步骤设置里的单选下拉（列表框）。选中的值放在隐藏的输入框里，选了就发 change，和别的参数走同一条路
"use strict";

// options：[值, 显示的字]；value 不在里面时显示第一项
function pickBox(name, options, value, label) {
  const on = options.find(([v]) => v === value) || options[0];
  const items = options.map(([v, text]) => `
    <button type="button" class="ctx-item dd-item ${v === on[0] ? "on" : ""}" data-ui="pick" data-pick-v="${escapeHtml(v)}" role="option"
      aria-selected="${v === on[0]}" title="${escapeHtml(text)}"><span>${escapeHtml(text)}</span>${v === on[0] ? icon("check") : ""}</button>`).join("");
  return `<div class="dd pick-box"><input type="hidden" data-ui="input" data-f="${name}" value="${escapeHtml(on[0])}">
    <button type="button" class="dd-trigger" data-ui="toggle" data-pick-open aria-haspopup="listbox" aria-expanded="false" aria-label="${escapeHtml(`${label}：${on[1]}`)}"
      title="${escapeHtml(on[1])}"><span>${escapeHtml(on[1])}</span>${icon("chevron")}</button>
    <div class="menu dd-pop" role="listbox" aria-label="${escapeHtml(label)}" hidden>${items}</div></div>`;
}

let pickOpen = null;  // 开着的是哪一步的哪个下拉

function setPickBox(box, open) {
  const pop = box.querySelector(".dd-pop"), trigger = box.querySelector(".dd-trigger");
  pop.hidden = !open;
  trigger.setAttribute("aria-expanded", open);
  pickOpen = open ? { step: S.workflow?.steps[S.selected]?.id, name: box.querySelector("input").dataset.f } : null;
  if (!open) return;
  fitDropdown(pop, box.closest(".scroller"));
  const on = pop.querySelector(".on");
  on.focus({ preventScroll: true });
  pop.scrollTop = Math.max(0, on.offsetTop + on.offsetHeight - pop.clientHeight + 8);
}

{
  const pane = $("#pane-step");
  const opened = () => pane.querySelector(".pick-box .dd-pop:not([hidden])")?.parentElement;
  pane.addEventListener("click", (e) => {
    const trigger = e.target.closest("[data-pick-open]"), item = e.target.closest("[data-pick-v]"), was = opened();
    if (was) setPickBox(was, false);
    if (trigger && trigger.parentElement !== was) setPickBox(trigger.parentElement, true);
    if (!item) return;
    const input = was.querySelector("input"), { f } = input.dataset;
    if (input.value !== item.dataset.pickV) {
      input.value = item.dataset.pickV;
      input.dispatchEvent(new Event("change", { bubbles: true }));  // 会重画整个面板
    }
    focusPickBox(f);
  });
  document.addEventListener("click", (e) => {
    const was = opened();
    if (was && clickedOutside(e, ".pick-box")) setPickBox(was, false);
  });
  // 键盘：↑ ↓ 换一项，Esc 收起；不让这几个键传到页面上（那里 ↑ ↓ 是换步骤、Esc 是不选步骤）
  pane.addEventListener("keydown", (e) => {
    const box = e.target.closest(".pick-box"), was = opened();
    if (!box) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step && !(e.key === "Escape" && was)) return;
    e.preventDefault();
    e.stopPropagation();
    if (!step) { setPickBox(was, false); return focusPickBox(was.querySelector("input").dataset.f); }
    if (!was) return setPickBox(box, true);
    const items = [...box.querySelectorAll("[data-pick-v]")];
    items[Math.max(0, Math.min(items.length - 1, items.indexOf(document.activeElement) + step))].focus();
  });
}

// 面板重画以后（自动保存、别处推来的改动）：还是这一步就接着开着
function restorePickBox() {
  if (!pickOpen) return;
  const box = $(`#pane-step .pick-box:has([data-f="${pickOpen.name}"])`);
  if (box && pickOpen.step === S.workflow?.steps[S.selected]?.id) setPickBox(box, true);
  else pickOpen = null;
}

function focusPickBox(name) {
  $(`#pane-step .pick-box:has([data-f="${name}"]) .dd-trigger`)?.focus();
}
