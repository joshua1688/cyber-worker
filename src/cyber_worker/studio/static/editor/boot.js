// 工作流编辑页：新手引导和启动
"use strict";

// ---------------- 新手引导 ----------------

function startTour() {
  const rec = recKbd();
  Tour.start([
    { el: "#run-bar", title: "先录，再空跑，最后执行",
      body: `点「录制」（或按 ${rec}），去目标窗口里像平时一样操作，再按一下停止。「空跑」走一遍但不发送，没问题再点「执行」。` },
    { el: "#steps-card", title: "录好的步骤",
      body: "点一步修改，拖动排序。带黄色 ⚠ 的还缺东西，点开就能看到怎么补。" },
    { el: "#canvas-area", title: "这一步点在哪",
      body: "选中一步，就显示当时的画面。点的位置不对，直接拖动编号。",
      before: () => setTab("step") },
    { el: "#btn-panic", title: "随时能停",
      body: `点「急停」（或按 <kbd>${escapeHtml(prettyKey(S.hotkey) || "急停热键")}</kbd>）马上停下。执行时你动一下鼠标，它也会停。` },
  ], "cw.tour.editor", () => setTab(S.selected >= 0 ? "step" : S.tab));
}

// 引导、空状态里显示的录制快捷键
function recKbd() {
  return `<kbd>${escapeHtml(prettyKey(S.recHotkey) || "Alt+R")}</kbd>`;
}
Commands.on("page.tour", () => { S.workflow?.steps[S.selected]?.action === "read" ? startMonitorTour() : startTour(); return ""; });

(async () => {
  const st = await attempt(() => api("GET", "/api/status"));
  if (st) {
    S.hotkey = st.panic_hotkey;
    S.recHotkey = st.record_hotkey;
    S.dryHotkey = st.dry_run_hotkey;
    S.recording = !!st.recording;
    S.stopping = !!st.stopping;
    // 配置的快捷键被别的软件占了、自动换成了备选：告诉用户
    (st.hotkey_notes || []).forEach((n) => toast(n, "info"));
  }
  // 审计页「去修改」带过来的：直接打开那个工作流、选中出问题的那一步
  const q = new URLSearchParams(location.search);
  const linked = fromLegacy(q.get("workflow") || q.get("flow") || q.get("macro"));
  if (!linked && !q.has("new")) return location.replace("/persona?home=1");
  await attempt(() => loadList(linked));
  if (q.get("step") && S.workflow) {
    const i = S.workflow.steps.findIndex((s) => s.id === q.get("step"));
    if (i >= 0) select(i);
  }
  if (q.has("new")) {
    S.newApp = q.get("app");  // 在某个应用里「录一个新工作流」：建在这个应用下
    quickStart();
  } else if (q.get("dry") && S.workflow) {
    run(true);  // 应用首页卡片上的「空跑」
  }
})();
