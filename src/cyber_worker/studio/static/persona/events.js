// 人格页：整页的点击和按键（一个入口分给各部分：测试、舞台、设定、记忆、大图）
"use strict";

MAIN.addEventListener("click", (e) => {
  if (e.target.closest("[data-wiz-skip]")) localStorage.setItem("cw.persona.skip", "1");
  const cell = e.target.closest("[data-mem-cell]");
  if (cell && !cell.querySelector(".pn-mt-ed")) {  // 点那段字 = 就地改这一格
    const row = cell.closest("[data-mem-row]");
    if (row) { S.memEdit = `${row.dataset.memRow}#${cell.dataset.memCell}`; render(); memFocusEdit(); return; }
  }
  const t = e.target.closest("button, [data-slot-edit], [data-close], [data-play], [data-pick-move], .pn-ladder");
  if (S.thingPick && clickedOutside(e, ".pn-th-k")) { S.thingPick = null; memRefreshRows(); }  // 点别处：收起类别菜单
  if (S.thingView && e.target.classList?.contains("pn-lb") && backdropClick(e, e.target)) { S.thingView = null; render(); return; }  // 点大图外面的暗处：关掉
  if (S.memMenu && clickedOutside(e, ".pn-mem-more")) {  // 点别处：收起「⋯」菜单；点的是按钮就接着做那个按钮的事
    S.memMenu = null;
    render();
    if (!t?.matches("button")) return;
  }
  if (!t || e.target.closest("[data-command]")) return;  // 走命令的按钮由 Commands 接（见文件末尾）
  const d = t.dataset;
  if (d.thingKind !== undefined) { S.thingPick = S.thingPick === d.thingKind ? null : d.thingKind; memRefreshRows(); return; }
  if (d.thingView !== undefined) {
    const [program, id, i] = d.thingView.split("|");
    S.thingView = { program, id, i: Number(i) || 0 }; render(); return;
  }
  if (S.thingView && d.thingStep !== undefined) { thingStep(Number(d.thingStep)); return; }
  if (S.thingView && d.thingGo !== undefined) { S.thingView.i = Number(d.thingGo); render(); return; }
  if ("thingClose" in d) { S.thingView = null; render(); return; }
  if (d.thingOpen !== undefined) { S.thingOpen.has(d.thingOpen) ? S.thingOpen.delete(d.thingOpen) : S.thingOpen.add(d.thingOpen); memRefreshRows(); return; }
  if ("close" in d) {
    if (t.classList.contains("pn-dialog") && !backdropClick(e, t)) return;  // 遮罩：按下和松开都在暗处才关
    dropPortraitChange();
    S.dialog = null; S.movePick = null; render();
    return;
  }
  if (d.memTab !== undefined) { S.memTab = d.memTab; S.memQ = ""; S.memEdit = null; S.memAdding = false; render(); return; }
  if (d.memSel !== undefined) { S.memSel = d.memSel; S.memQ = ""; S.memEdit = null; S.memMenu = null; render(); document.querySelector(".pn-mt-b")?.scrollTo(0, 0); return; }
  if (d.memTree !== undefined) { S.memTreeFold.has(d.memTree) ? S.memTreeFold.delete(d.memTree) : S.memTreeFold.add(d.memTree); memRefreshTree(); return; }
  if (d.memSort !== undefined) {
    S.memSort = S.memSort.by === d.memSort ? { by: d.memSort, dir: -S.memSort.dir } : { by: d.memSort, dir: -1 };
    render(); return;
  }
  if (d.memFold !== undefined) { S.memFold.has(d.memFold) ? S.memFold.delete(d.memFold) : S.memFold.add(d.memFold); memRefreshRows(); return; }
  if ("memClear" in d) { S.memQ = ""; const q = document.getElementById("mem-q"); if (q) { q.value = ""; q.focus(); } memRefreshRows(); return; }
  if (d.memMore !== undefined) { S.memMenu = S.memMenu === d.memMore ? null : d.memMore; render(); return; }
  if ("memAdding" in d) { S.memAdding = true; render(); document.getElementById("mem-input")?.focus(); return; }
  if (d.test) { testLevel(d.test === "up" ? 1 : d.test === "down" ? -1 : "reset"); return; }
  if ("log" in d) { S.logOpen = !S.logOpen; render(); return; }
  if (d.ptab) { S.portraitTab = d.ptab; render(); return; }
  if ("portraitUndo" in d) { undoUpload(); return; }
  if ("portraitOk" in d) { S.portraitOpen = null; S.dialog = null; render(); return; }
  if (d.portrait) { setPortrait(d.portrait); return; }
  if (d.play !== undefined) {
    const p = Growth.load();
    Greet.demo(Number(d.play), p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖"));
    return;
  }
  if (d.pickMove !== undefined) {  // 只是试：点「好了」才换上，所以直接改样子，不存
    S.movePick = Number(d.pickMove);
    const p = Growth.load(), using = Growth.moveOf(p);
    document.querySelectorAll("[data-pick-move]").forEach((n) => {
      const i = Number(n.dataset.pickMove);
      n.classList.toggle("now", i === S.movePick);
      n.querySelector("em").textContent = moveTag(i, using, S.movePick);
    });
    Greet.demo(S.movePick, p.portrait?.startsWith("data:") ? `<img src="${p.portrait}" alt="">` : esc(p.portrait || "🤖"));
    return;
  }
  if (S.wiz) return wizClick(t);
  if (d.slotEdit) { S.slotEdit = d.slotEdit; S.adding = null; render(); const box = document.getElementById("slot-edit"); fitInput(box); box?.focus(); box?.select(); return; }
  if (d.adding) { S.adding = d.adding; S.slotEdit = null; render(); }
});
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
