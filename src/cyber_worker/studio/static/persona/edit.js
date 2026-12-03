// 人格页：就地改字、换形象、上传、拖动作息时间条
"use strict";

// 输入时不能重画输入框，否则拼音会被打断、打不了中文。只更新下面的结果
function refreshPaste() {
  const a = analyze(S.wiz.paste);
  document.querySelector(".pn-found").innerHTML = `<span>看出来了</span>${a.found.map((t) => `<b>${esc(t)}</b>`).join("") || "<em>贴几句就有</em>"}`;
  document.querySelector("[data-wiz-done]").disabled = !a.lines;
}
MAIN.addEventListener("compositionend", (e) => {
  if (e.target.id !== "wiz-paste") return;
  S.wiz.paste = e.target.value;
  saveDraft();
  refreshPaste();
});
MAIN.addEventListener("input", (e) => {
  const t = e.target;
  if (S.wiz) queueMicrotask(saveDraft);
  if (t.id === "edit-name") { const v = t.value.trim(); if (v) { const c = Growth.load(); c.name = v; Growth.save(c); document.querySelector(".pn-who h1 button").textContent = v; } return; }
  if (t.id === "wiz-name") { S.wiz.name = t.value; document.querySelector("[data-wiz-next]").disabled = !wizOk(S.wiz); document.querySelector(".pn-wiz-card h1").textContent = t.value || "你的角色"; }
  else if (t.id === "wiz-people") S.wiz.people = t.value;
  else if (t.id === "wiz-paste") { S.wiz.paste = t.value; if (!e.isComposing) refreshPaste(); }
});
function commitWizAdd(input) {
  const w = S.wiz, key = input.dataset.key, v = input.value.trim();
  w.adding = null;
  if (v && !w[key].includes(v)) {
    w[key] = [...w[key], v];
    w.quip = react(w, key === "likes" ? QUIPS.customLike : QUIPS.customLimit, v);
  }
  renderWizard();
}
// 新手测试这一步没有「取消」：传过图就多一个「取消上传」，回到传图之前选的形象
function undoUpload() {
  S.wiz.portrait = S.wiz.portraitBefore || null;
  S.wiz.portraitBefore = null;
  S.wiz.quip = "";
  renderWizard();
}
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
function thingStep(d) {  // 大图里左右翻，到头了从另一头接上
  const x = (S.mem?.things || []).find((t) => t.program === S.thingView.program && t.id === S.thingView.id);
  const n = x?.looks?.length || 1;
  S.thingView.i = (S.thingView.i + d + n) % n; render();
}
document.addEventListener("keydown", (e) => {
  if (S.thingView && S.dialog === "memory") {  // 看大图时：Esc 先关大图，← → 翻
    if (e.key === "Escape") { S.thingView = null; render(); return; }
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); thingStep(e.key === "ArrowLeft" ? -1 : 1); return; }
  }
  if (e.key === "Escape" && S.dialog === "memory" && S.memMenu) { S.memMenu = null; render(); return; }  // 先收起「⋯」菜单
  if (e.key === "Escape" && S.dialog === "memory" && (S.memEdit || e.target.id === "mem-input")) {  // 先收起菜单 / 取消新增、改字，再按一次才关窗
    S.memEdit = null; S.memAdding = false; render(); return;
  }
  if (e.key === "Escape" && S.dialog) { dropPortraitChange(); S.dialog = null; S.movePick = null; render(); }
  if ((e.key === "Enter" || e.key === " ") && e.target.matches?.(".pn-move[role=button], .pn-ladder")) { e.preventDefault(); e.target.click(); }
  else if (e.key === "Escape" && S.logOpen) { S.logOpen = false; render(); }
});
// 点别处收起最近修炼
document.addEventListener("click", (e) => {
  if (S.logOpen && !S.dialog && clickedOutside(e, ".pn-side, [data-log]")) { S.logOpen = false; render(); }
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

function startTour() {
  Tour.start([
    { el: ".pn-stage", title: "这是你的角色", body: "点形象可以换图，点名字可以改名字。进度条走满就能突破到下一个境界。" },
    { el: ".pn-ladder", title: "境界", body: "修为涨够就突破，每个境界解锁一招，点这里看。招式只是样子不同，能做的事不变。" },
    { el: ".pn-badge", title: "最近修炼", body: "点开看它最近学到了什么。你审核得越多，它学得越多。" },
    { el: ".pn-tiles", title: "角色设定", body: "点一块就能改，改完马上保存。「记忆」里是它记得的你和它学会的本事，解锁的招式也在这里换。" },
  ], "cw.tour.persona", () => render());
}

