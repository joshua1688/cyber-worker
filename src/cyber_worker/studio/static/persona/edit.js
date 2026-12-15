// 人格页：就地改字、换形象、上传形象、拖动作息时间条，设定窗里的改动
"use strict";

// 设定窗里点的（个性格子、加减列表、性别年龄）：页面上就地改、马上存（和以前一样，不走后台写修炼记录）
Commands.on("persona.stat", ({ field, value, delta }) => {
  update((p) => { p[field] = Math.max(1, Math.min(10, value ?? (p[field] ?? 5) + (delta || 0))); });
  return "";
});
Commands.on("persona.add", ({ field, value }) => {
  update((p) => { const l = p[field] || (p[field] = []); if (!l.includes(value)) l.push(value); });
  return "";
});
Commands.on("persona.remove", ({ field, value }) => {
  update((p) => { p[field] = (p[field] || []).filter((x) => x !== value); });
  return "";
});
Commands.on("persona.who", ({ field, value }) => { update((p) => { p[field] = value; }); return ""; });
MAIN.addEventListener("input", (e) => {
  const t = e.target;
  if (S.wiz) queueMicrotask(saveDraft);
  if (t.id === "edit-name") { const v = t.value.trim(); if (v) { const c = Growth.load(); c.name = v; Growth.save(c); document.querySelector(".pn-who h1 button").textContent = v; } return; }
  if (t.id === "wiz-name") { S.wiz.name = t.value; document.querySelector("[data-wiz-next]").disabled = !wizOk(S.wiz); document.querySelector(".pn-wiz-card h1").textContent = t.value || "你的角色"; }
  else if (t.id === "wiz-people") S.wiz.people = t.value;
  else if (t.id === "wiz-paste") { S.wiz.paste = t.value; if (!e.isComposing) refreshPaste(); }
});
// 换形象的框：选了马上看到效果，点「取消」、按 Esc 或点框外面，回到打开时的形象
function dropPortraitChange() {
  if (S.dialog === "portrait" && S.portraitOpen) {
    const p = Growth.load();
    p.portrait = S.portraitOpen;
    Growth.save(p);
  }
  S.portraitOpen = null;
}
function setPortrait(value) {
  if (S.wiz) {
    if (value.startsWith("data:") && !S.wiz.portrait?.startsWith("data:")) S.wiz.portraitBefore = S.wiz.portrait;
    S.wiz.portrait = value;
    S.wiz.portraitSet = true;
    S.wiz.quip = QUIPS.lookOf[value] || react(S.wiz, QUIPS.look, value.slice(0, 40));  // 说的是点中的这个头像；自己传的图用通用那几句
    renderWizard();
  } else update((p) => { p.portrait = value; });
}
// 方块里改字时，下面那条线跟着字的长短走：输入框宽度量出来的字宽
const measure = document.createElement("canvas").getContext("2d");
function fitInput(box) {
  if (!box) return;
  const s = getComputedStyle(box);
  measure.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
  box.style.width = `${Math.ceil(measure.measureText(box.value || box.placeholder || " ").width) + 4}px`;
}
MAIN.addEventListener("input", (e) => { if (e.target.id === "slot-edit" && e.target.closest(".pn-slot")) fitInput(e.target); });
// 改一个已有的：空着、没改、和别的重了就收起，不动原来的
function commitSlotEdit(input) {
  const key = input.dataset.key, i = +input.dataset.i, v = input.value.trim();
  S.slotEdit = null;
  const list = Growth.load()[key] || [];
  if (v && v !== list[i] && !list.includes(v)) update((p) => { p[key][i] = v; });
  else render();
}
function commitSlot(input) {
  const key = input.dataset.add, v = input.value.trim();
  S.adding = null;
  if (v) update((p) => { if (!p[key].includes(v)) p[key].push(v); });
  else render();
}
MAIN.addEventListener("keydown", (e) => {
  const t = e.target;
  if (e.isComposing) return;
  if (t.id === "wiz-add") {
    if (e.key === "Enter") commitWizAdd(t);
    if (e.key === "Escape") { S.wiz.adding = null; renderWizard(); }
    return;
  }
  if (t.id === "slot-edit") {
    if (e.key === "Enter") commitSlotEdit(t);
    if (e.key === "Escape") { S.slotEdit = null; render(); }
    return;
  }
  if (t.id === "slot-input") {
    if (e.key === "Enter") commitSlot(t);
    if (e.key === "Escape") { S.adding = null; render(); }
  } else if (S.wiz && e.key === "Enter" && t.tagName === "INPUT" && wizOk(S.wiz)) {
    if (S.wiz.step === STEPS.length - 1) S.wiz.view = "profile";
    else S.wiz.step = stepFrom(S.wiz, 1);
    S.wiz.quip = "";
    renderWizard();
  }
});
// 点输入框以外的地方 = 保存（全站规矩：回车和点外面都算数，Esc 才是不改）；空着或者没改就收起
MAIN.addEventListener("focusout", (e) => {
  const t = e.target;
  if (t.id === "wiz-add" && S.wiz?.adding) { commitWizAdd(t); return; }
  if (t.id === "slot-input" && S.adding) commitSlot(t);
  if (t.id === "slot-edit" && S.slotEdit) commitSlotEdit(t);
  if (t.id === "mem-input" && S.memAdding) {
    const text = t.value.trim();
    S.memAdding = false;
    if (text) memDo("POST", "/api/memory/about", { content: text }); else render();
  }
  if (t.classList?.contains("pn-mt-ed") && t.id !== "mem-input" && S.memEdit) {
    const row = t.closest("[data-mem-row]");
    if (row && t.value.trim() && t.value !== t.defaultValue) memSaveRow(row);
    else { S.memEdit = null; render(); }
  }
});
// 拖动时间条选时段
let drag = null;
MAIN.addEventListener("pointerdown", (e) => {
  const cell = e.target.closest("[data-hours] i");
  if (!cell) return;
  e.preventDefault();
  const value = !cell.classList.contains("on");
  drag = { key: cell.parentElement.dataset.hours, value };
  setHour(cell, value);
});
MAIN.addEventListener("pointerover", (e) => {
  const cell = e.target.closest("[data-hours] i");
  if (drag && cell && cell.parentElement.dataset.hours === drag.key) setHour(cell, drag.value);
});
function setHour(cell, on) {
  cell.classList.toggle("on", on);
  cell.dataset.tip = hourTip(+cell.dataset.h, on);
  Tip.refresh(cell);
}
document.addEventListener("pointerup", () => {
  if (!drag) return;
  const key = drag.key;
  drag = null;
  const on = [...document.querySelectorAll(`[data-hours="${key}"] i.on`)].map((i) => +i.dataset.h);
  update((p) => { p[key] = on; });
});
const MAX_PORTRAIT = 1500000;
// 上传形象：缩小后存本机
MAIN.addEventListener("change", (e) => {
  if (!e.target.classList?.contains("portrait-file") || !e.target.files[0]) return;
  const img = new Image();
  img.onload = () => {
    const scale = Math.min(1, 640 / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = img.width * scale; c.height = img.height * scale;
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    URL.revokeObjectURL(img.src);
    const url = c.toDataURL("image/jpeg", 0.85);
    if (url.length > MAX_PORTRAIT) { toast("这张图太大，存不下：换一张小一点的", true); return; }
    setPortrait(url);
  };
  img.onerror = () => toast("这个文件打不开：换一张 PNG 或 JPG 图片", true);
  img.src = URL.createObjectURL(e.target.files[0]);
});
