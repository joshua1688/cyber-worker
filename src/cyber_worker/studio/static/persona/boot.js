// 人格页：地址（/init 只有测试、/persona 要先有角色；全新的用户先去学用助手）、启动、新手引导
"use strict";

function startTour() {
  Tour.start([
    { el: ".pn-stage", title: "这是你的角色", body: "点形象可以换图，点名字可以改名字。进度条走满就能突破到下一个境界。" },
    { el: ".pn-ladder", title: "境界", body: "修为涨够就突破，每个境界解锁一招，点这里看。招式只是样子不同，能做的事不变。" },
    { el: ".pn-badge", title: "最近修炼", body: "点开看它最近学到了什么。你审核得越多，它学得越多。" },
    { el: ".pn-tiles", title: "角色设定", body: "点一块就能改，改完马上保存。「记忆」里是它记得的你和它学会的本事，解锁的招式也在这里换。" },
  ], "cw.tour.persona", () => render());
}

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
// 全新的用户：先去应用页教会用助手（assistant/onboard.js），教完它再带回 /init 做测试
const untaught = () => {
  try { return localStorage.getItem("cw.onboard") !== "done" && !Object.keys(localStorage).some((k) => k.startsWith("cw.tour.")); } catch { return false; }
};
let goTo = null;
if (!hasCharacter && !preview && !retesting && untaught()) goTo = "/apps";
else if (onInit) {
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
  connectEvents((ev) => {
    if (ev.type === "settings") Settings.applyRemote(ev);
    if (ev.type === "memory") window.reloadMem?.();
  });
  hydrateIcons();
  if (onInit) document.title = "初始设定 · 赛博打工人";
  if (onInit) S.wiz = loadDraft(retesting);
  if (retesting && !S.wiz) startRetest();
  else render();
  // 助手改了人格（「换个温和点的语气」）：工作室推过来，页面跟着变；正在做测试、正在改一格字时不打断
  window.addEventListener("cw:persona", () => { if (!S.wiz && !S.slotEdit && !document.activeElement?.matches("input, textarea")) render(); });
  window.addEventListener("cw:xp-landed", (e) => xpLanded(e.detail));
  if (!onInit) {
    if (preview === "up") Growth.celebrate(Growth.load(), Math.max(0, Growth.realm(Growth.load().xp).i - 1));
    api("GET", "/api/apps").then((a) => {
      const apps = Array.isArray(a) ? a : a.apps || [];
      S.hasWorkflow = apps.some((x) => x.workflows?.length);
      if (S.hasWorkflow && !S.dialog && !S.adding) render();
    }).catch(() => {});
    Commands.on("page.tour", () => { startTour(); return ""; });
    window.addEventListener("cw:tour-end", () => render());  // 看过这一页的说明，加的修为马上算上
    const memTab = params.get("memory");  // 从助手的「记忆更新」点「管理记忆」过来：直接打开记忆
    if (memTab) {
      history.replaceState(null, "", "/persona");
      S.openMem = memTab === "skill" ? "skill" : "about";  // 记忆读回来再打开（loadMem）
    }
  }
}
loadMem();
