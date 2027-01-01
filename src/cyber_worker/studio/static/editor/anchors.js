// 工作流编辑页：框页面锚点，页面自动分给同一窗口的输入 / 发送步骤
"use strict";

Commands.on("editor.anchor", () => {
  if (!S.workflow) throw new Error("编辑器里还没打开工作流");
  setAnchorMode(!S.anchorMode || S.regionFor !== "anchor");
  return "";
});
function setAnchorMode(on, purpose = "anchor") {
  S.anchorMode = on;
  S.regionFor = on ? purpose : "anchor";
  stage.setAnchorMode(on);
  stage.tapOk = on && purpose === "signal";  // 点红点：点一下就行，不用拖
  $("#anchor-reset").hidden = !(on && purpose === "signal" && S.workflow?.auto?.signal);  // 已经点过：可以重置成不用
  $("#btn-anchor-mode").classList.toggle("on", on && purpose === "anchor");
  $("#anchor-bar").hidden = !on;
  $("#anchor-form").hidden = true;
  $("#anchor-hint").textContent = purpose === "target"
    ? "在画面上框出这一步要点的东西（头像、按钮、文字），执行时会在窗口里找到它再点"
    : purpose === "textRegion" ? "框出要在哪一块里找这段字（比如整个会话列表）：只认这一块，快，也不会被别处同样的字带偏"
    : purpose === "readRegion" ? "框出要盯的那块（比如整个聊天记录区）：执行到这一步就把里面的字读出来，图片记成「[图片]」"
    : purpose === "condRegion" ? "框出要看的那一块：只在这里面找这段字"
    : purpose === "signal" ? "在画面上点一下红点（有新消息时出现的小数字），或者拖出一小块：这块变了才去读。画面上没有红点的话，先点右上角「截图」"
    : "在画面上拖出一块这个页面独有、不会变化的区域（按钮、标题），别选头像和正文";
  $("#page-names").innerHTML = Object.keys(S.detail?.pages || {}).map((n) => `<option value="${escapeHtml(n)}">`).join("");
  if (on && S.frame === "shot") {
    S.frame = frameOf("latest") ? "latest" : "reference";
    showFrame();
  }
}
$("#anchor-reset").addEventListener("click", () => {
  setAnchorMode(false);
  setAuto((a) => Object.assign(a, { signal: null, signal_win: null }));
  toast("触发区域去掉了：跟着名字找那一行", "info");
});
$("#anchor-cancel").addEventListener("click", () => {
  S.anchorFor = null;
  setAnchorMode(false);
});
$("#anchor-page").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("#anchor-ok").click();
});
$("#anchor-ok").addEventListener("click", () => singleFlight("editor.add_anchor", addAnchor));
async function addAnchor() {
  const page = $("#anchor-page").value.trim();
  if (!page) return toast("给页面起个名字", true);
  if (!(await ensureSaved())) return;
  const d = await attempt(() => api("POST", `/api/workflows/${S.id}/anchors`, { page, ...stage.region, ...frameParams() }));
  if (d) {
    applyDetail(d);
    setAnchorMode(false);
    $("#anchor-page").value = "";
    toast(`已添加锚点：${page}`);
    // 从某一步的「我自己框」来的：这个页面直接给那一步
    const asked = S.workflow.steps.findIndex((x) => x.id === S.anchorFor);
    S.anchorFor = null;
    if (asked >= 0 && pageWins(page).has(S.workflow.steps[asked].win || null)) {
      const key = S.workflow.steps[asked].action === "wait_page" ? "page" : "expected_page";
      if (S.workflow.steps[asked][key] !== page) mutate((sc) => (sc.steps[asked][key] = page));
    }
    await autoAssignPage(page);
  }
}

function nextPageName() {
  const used = new Set(Object.keys(S.detail?.pages || {}));
  let n = 1;
  while (used.has(`页面${n}`)) n++;
  return `页面${n}`;
}

// 页面的锚点截自哪些窗口（null = 主窗口）：页面只能用在同一个窗口的步骤上
function pageWins(page) {
  return new Set((S.detail?.pages?.[page] || []).map((a) => a.win || null));
}

// 页面锚点所在的窗口；这个页面还没有锚点就用 fallback
function pageWindow(page, fallback = null) {
  const wins = [...pageWins(page)];
  return wins.length ? wins[0] : fallback;
}

// 同一窗口里的输入 / 发送步骤还没指定页面的，自动填上 page 并保存。别的窗口的步骤不填：
// 主窗口的锚点拿去核对聊天窗口，永远对不上
async function autoAssignPage(page) {
  const wins = pageWins(page);
  const idx = S.workflow.steps
    .map((s, i) => (NEEDS_PAGE(s) && !s.expected_page && wins.has(s.win || null) ? i : -1))
    .filter((i) => i >= 0);
  if (!idx.length) return;
  mutate((sc) => idx.forEach((i) => (sc.steps[i].expected_page = page)));
  if (await ensureSaved()) toast(`已把「${page}」设为第 ${idx.map((i) => actionNo(S.workflow.steps, i)).join("、")} 步的所在页面`);
}
