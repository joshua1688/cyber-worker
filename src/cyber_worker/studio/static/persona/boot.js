// 人格页：地址（/init、/persona）和启动
"use strict";

// 地址：/init 是初始化，只有测试；测完才进 /persona。还没有角色就进不了人格页
const params = new URLSearchParams(location.search);
const preview = params.get("preview");
if (preview === "gold") {
  const xp = Number(params.get("xp"));
  Growth.save({ ...structuredClone(SAMPLE), xp: Number.isFinite(xp) && xp > 0 ? xp : SAMPLE.xp });
}
if (preview === "new") { localStorage.removeItem(DRAFT_KEY); localStorage.removeItem("cw.persona"); localStorage.removeItem("cw.persona.skip"); Growth.renderPill(); }

const onInit = location.pathname === "/init";
const retesting = onInit && params.has("reset");
// 这个浏览器里还没有角色（换了浏览器、清过数据）：先问工作室要，有就不用重做测试
if (!Growth.load() && !preview) {
  try {
    const x = new XMLHttpRequest();
    x.open("GET", "/api/persona", false);  // 决定去哪个页面之前要知道：同步问一下，只在副本是空的时候
    x.send();
    const got = JSON.parse(x.responseText).persona;
    if (got) localStorage.setItem("cw.persona", JSON.stringify(got));
  } catch (e) { /* 问不到就当没有 */ }
}
const hasCharacter = !!Growth.load();
let goTo = null;
if (onInit) {
  if (hasCharacter && !retesting) goTo = "/persona";
  else if (retesting && !hasCharacter) goTo = "/init";
} else if (!hasCharacter) {
  goTo = params.has("home") && localStorage.getItem("cw.persona.skip") ? "/apps" : "/init";
} else if (preview || params.has("home")) {
  history.replaceState(null, "", "/persona");
}

if (goTo) {
  location.replace(goTo);
} else {
  connectEvents((ev) => { if (ev.type === "settings") Settings.applyRemote(ev); });
  hydrateIcons();
  if (onInit) document.title = "初始设定 · 赛博打工人";
  if (onInit) S.wiz = loadDraft(retesting);
  if (retesting && !S.wiz) startRetest();
  else render();
  // 助手改了人格（「换个温和点的语气」）：工作室推过来，页面跟着变；正在做测试、正在改一格字时不打断
  window.addEventListener("cw:persona", () => { if (!S.wiz && !S.slotEdit && !document.activeElement?.matches("input, textarea")) render(); });
  if (!onInit) {
    if (preview === "up") Growth.celebrate(Growth.load(), Math.max(0, Growth.realm(Growth.load().xp).i - 1));
    api("GET", "/api/apps").then((a) => {
      const apps = Array.isArray(a) ? a : a.apps || [];
      S.hasFlow = apps.some((x) => x.flows?.length);
      if (S.hasFlow && !S.dialog && !S.adding) render();
    }).catch(() => {});
    document.getElementById("btn-tour").addEventListener("click", startTour);
    const memTab = params.get("memory");  // 从助手的「记忆更新」点「管理记忆」过来：直接打开记忆
    if (memTab) {
      history.replaceState(null, "", "/persona");
      S.openMem = memTab === "skill" ? "skill" : "about";  // 记忆读回来再打开（loadMem）
    } else if (!Tour.seen("cw.tour.persona")) startTour();
  }
}
loadMem();
MAIN.addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  if (e.target.id === "mem-input" && e.key === "Enter") {
    const text = e.target.value.trim();
    S.memAdding = false;
    if (text) memDo("POST", "/api/memory/about", { content: text }); else render();
    return;
  }
  const row = e.target.classList?.contains("pn-mt-ed") && e.target.closest("[data-mem-row]");
  if (row && e.key === "Enter" && !e.shiftKey) { e.preventDefault(); memSaveRow(row); }  // 回车保存，Shift+回车换行
});
MAIN.addEventListener("input", (e) => {
  if (e.target.classList?.contains("pn-mt-ed")) memGrow(e.target);
  if (e.isComposing) return;  // 输入法还在拼字：等 compositionend
  if (e.target.id === "mem-q") { S.memQ = e.target.value; memRefreshRows(); }
  if (e.target.id === "mem-appq") { S.memAppQ = e.target.value; memRefreshTree(); }
});
MAIN.addEventListener("compositionend", (e) => {
  if (e.target.id === "mem-q") { S.memQ = e.target.value; memRefreshRows(); }
  if (e.target.id === "mem-appq") { S.memAppQ = e.target.value; memRefreshTree(); }
});
