// 流程编辑页：「＋」添加菜单和步骤右键菜单（在后面 / 前面添加、换成、复制、删除）
"use strict";

// 「＋ 添加」下拉：选一种就插在选中的步骤后面
function setAddMenu(open) {
  $("#add-menu").hidden = !open;
  $("#btn-add").setAttribute("aria-expanded", open);
}
$("#add-menu").addEventListener("click", (e) => {
  if (toggleGroup(e)) return renderAddMenu();
});
Commands.on("editor.add_step", ({ kind }) => {
  if (!S.flow) throw new Error("编辑器里还没打开流程");
  setAddMenu(false);
  addStep(kind);
  return "";
});
$("#btn-add").addEventListener("click", (e) => {
  e.stopPropagation();
  if ($("#add-menu").hidden) renderAddMenu();
  setAddMenu($("#add-menu").hidden);
});
document.addEventListener("click", (e) => {
  if (clickedOutside(e, "#add-group")) setAddMenu(false);
});

// 右键一步：在后面添加 / 在前面添加 / 换成 / 复制一份 / 删除；「添加」「换成」往右弹出 8 种步骤类型。
// 在列表空白处右键（或空流程里点「手动添加一步」）：直接是类型，加在最后
const MENU = { i: -1, sub: null };
const SUB_TITLE = { after: "在后面添加", before: "在前面添加", change: "换成", end: "添加到最后" };
// 子菜单（在后面添加 / 换成…）照搬添加菜单，连分组标题一起；换成时去掉现在这种，去掉后空了的分组不要标题
// 添加步骤的菜单都是折叠的（加号、在后面添加、在前面添加、换成）：一次开一组，记住上次开的。
// 只有一项的组也折叠，每行样子一致（用户的决定）。步骤种类写在 index.html 的 #add-menu 里，第一次用时读出来
const GROUP_COLOR = { 鼠标: "orange", 键盘: "info", 读取: "teal", 控制: "violet" };
let typeGroups = null;
function readTypeGroups() {
  if (typeGroups) return typeGroups;
  typeGroups = [];
  for (const el of $("#add-menu").children) {
    if (el.classList.contains("menu-group")) typeGroups.push({ name: el.textContent.trim(), items: [] });
    else if (el.classList.contains("add-item")) typeGroups.at(-1).items.push(el);
  }
  typeGroups.title = $("#add-menu .menu-title").outerHTML;
  return typeGroups;
}
const openGroup = () => localStorage.getItem("cw.addGroup") ?? "鼠标";
function typeItems(skip, plain = false, attr = "data-pick") {
  const open = openGroup();
  return readTypeGroups().map((g) => {
    const items = g.items.filter((el) => el.dataset.add !== skip && !(plain && el.dataset.add in CTRL));
    // 「＋」菜单里点了就加一步（命令 editor.add_step）；「在后面添加 / 换成」里只是选种类
    const html = items.map((el) => el.outerHTML.replace(/data-ui="pick" data-add="(\w+)"/, attr === "data-add"
      ? `data-command="editor.add_step" data-args='{"kind":"$1"}' data-add="$1"` : `data-ui="pick" ${attr}="$1"`));
    if (!items.length) return "";  // 「换成」时这一组没有可选的
    const on = g.name === open;
    const color = GROUP_COLOR[g.name];
    const mini = on ? "" : `<span class="fold-mini" ${color ? `style="color:var(--${color})"` : ""}>${items.map((el) => el.querySelector("svg").outerHTML).join("")}</span>`;
    return `<button type="button" class="fold-head ${on ? "open" : ""}" data-ui="toggle" data-group="${g.name}" aria-expanded="${on}"><b>${g.name}</b><span class="fold-tail">${mini}${icon("chevron")}</span></button>`
      + (on ? `<div class="fold-body">${html.join("")}</div>` : "");
  }).join("");
}
function renderAddMenu() {
  const groups = readTypeGroups();
  $("#add-menu").innerHTML = groups.title + typeItems(null, false, "data-add");
}
// 点组名：展开它（再点收起），只重画这个菜单。stopPropagation：重画后点的按钮没了，外面判断「点在菜单外」会误关
function toggleGroup(e) {
  const head = e.target.closest("[data-group]");
  if (!head) return false;
  e.stopPropagation();
  localStorage.setItem("cw.addGroup", openGroup() === head.dataset.group ? "" : head.dataset.group);
  return true;
}
function placeMenu(el, x, y) {
  el.hidden = false;
  const r = el.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(x, innerWidth - r.width - 8))}px`;
  el.style.top = `${Math.max(8, Math.min(y, innerHeight - r.height - 8))}px`;
}
function closeStepMenus() {
  $("#step-menu").hidden = $("#step-submenu").hidden = true;
  MENU.sub = null;
}
function openStepMenu(i, x, y) {
  MENU.i = i;
  const item = (attr, ico, text, tail = "›", cls = "") =>
    `<button type="button" class="ctx-item ${cls}" data-ui="pick" role="menuitem" ${attr}>${icon(ico)}<span>${text}</span><i>${tail}</i></button>`;
  $("#step-menu").innerHTML = item('data-sub="after"', "plus", "在后面添加")
    + item('data-sub="before"', "plus", "在前面添加")
    + (isCtrl(S.flow.steps[i]) ? "" : item('data-sub="change"', "loop", "换成"))
    + `<div class="menu-sep"></div>`
    + item('data-act="dup"', "copy", "复制一份", "<kbd>Ctrl+D</kbd>")
    + item('data-act="del"', "trash", "删除", "<kbd>Del</kbd>", "danger");
  $("#step-submenu").hidden = true;
  placeMenu($("#step-menu"), x, y);
}
function openSub(kind, anchor) {
  if (MENU.sub === kind && !$("#step-submenu").hidden) return;
  MENU.sub = kind;
  $$("#step-menu [data-sub]").forEach((b) => b.classList.toggle("on", b.dataset.sub === kind));
  const sub = $("#step-submenu");
  sub.innerHTML = `<div class="menu-title menu-head">${icon(kind === "change" ? "swap" : "plus")}${SUB_TITLE[kind]}</div>`
    + typeItems(kind === "change" ? S.flow.steps[MENU.i]?.action : null, kind === "change");
  sub.hidden = false;
  const r = anchor.getBoundingClientRect();
  const w = sub.getBoundingClientRect().width;
  placeMenu(sub, r.right + 4 + w > innerWidth ? r.left - w - 4 : r.right + 4, r.top - 6);
}
function openEndMenu(anchor, x, y) {
  if (!S.flow) return;
  MENU.i = -1;
  $("#step-menu").hidden = true;
  MENU.sub = "end";
  const sub = $("#step-submenu");
  sub.innerHTML = `<div class="menu-title menu-head">${icon("plus")}${SUB_TITLE.end}</div>${typeItems(null)}`;
  if (anchor) {
    const r = anchor.getBoundingClientRect();
    placeMenu(sub, r.left, r.bottom + 4);
  } else placeMenu(sub, x, y);
}
$("#step-menu").addEventListener("mouseover", (e) => {
  const b = e.target.closest("[data-sub]");
  if (b) openSub(b.dataset.sub, b);
});
$("#step-menu").addEventListener("click", (e) => {
  const sub = e.target.closest("[data-sub]");
  if (sub) return openSub(sub.dataset.sub, sub);
  const act = e.target.closest("[data-act]")?.dataset.act;
  const i = MENU.i;
  closeStepMenus();
  if (act === "dup") duplicateStep(i);
  else if (act === "del") {
    S.checked.clear();
    S.selected = i;
    deleteSteps();
  }
});
$("#step-submenu").addEventListener("click", (e) => {
  if (toggleGroup(e)) {
    const sub = $("#step-submenu");
    const { left, top } = sub.getBoundingClientRect();
    const head = sub.querySelector(".menu-head").outerHTML;
    const change = MENU.sub === "change";
    sub.innerHTML = head + typeItems(change ? S.flow.steps[MENU.i]?.action : null, change);
    return placeMenu(sub, left, top);  // 变高了也不出屏幕
  }
  const kind = e.target.closest("[data-pick]")?.dataset.pick;
  if (!kind) return;
  const { i, sub } = MENU;
  closeStepMenus();
  if (sub === "after") addAfter(kind, i);
  else if (sub === "before") addBefore(kind, i);
  else if (sub === "change") changeStep(i, kind);
  else addStep(kind);
});
list.addEventListener("contextmenu", (e) => {
  const li = e.target.closest("li");
  if (!li || li.classList.contains("recording")) return;
  e.preventDefault();
  const i = +li.dataset.i;
  if (i !== S.selected) select(i);
  openStepMenu(i, e.clientX, e.clientY);
});
$("#steps-card").addEventListener("contextmenu", (e) => {
  if (e.defaultPrevented || e.target.closest("li, .card-head, input, textarea, button") || !S.flow || S.recording) return;
  e.preventDefault();
  openEndMenu(null, e.clientX, e.clientY);
});
document.addEventListener("mousedown", (e) => {
  if (!e.target.closest("#step-menu, #step-submenu, [data-more], [data-empty]")) closeStepMenus();
});
window.addEventListener("resize", closeStepMenus);
$("#step-list").addEventListener("scroll", closeStepMenus);
