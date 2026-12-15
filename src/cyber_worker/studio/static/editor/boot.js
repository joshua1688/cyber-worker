// 流程编辑页：新手引导和启动
"use strict";

// ---------------- 新手引导 ----------------

function startTour() {
  const rec = recKbd();
  Tour.start([
    { el: "#flow-picker", title: "现在在哪个应用、哪个流程",
      body: "「QQ › 群聊天」：这是 QQ 应用里的「群聊天」这个流程。左边的「‹」回到 QQ 的首页，那里能看到它的所有流程；点这一栏可以直接切到别的流程、新建流程。改动会自动保存，不用点保存；Ctrl/⌘+Z 撤销。" },
    { el: "#run-bar", title: "录制 → 空跑 → 执行",
      body: `点「录制」或在任何窗口里按 ${rec}，到目标窗口里像平时一样操作，再按一下就停止。录完点「空跑」（或在任何窗口里按 <kbd>${escapeHtml(prettyKey(S.dryHotkey) || "Alt+T")}</kbd>）完整走一遍但不发送；确认没问题再点「执行」，要点两次确认。执行会真的发送，所以没有全局快捷键。` },
    { el: "#steps-card", title: "步骤列表",
      body: "点一行编辑，拖动排序，勾选后批量删除。右键一步（或点它右边的 ⋯）可以在前后添加一步、换成别的类型、复制、删除；顶部的「＋」加在最后。黄色 ⚠ 表示这一步还缺东西：点开这一步，右边会说明原因，大多一点按钮就能修好。" },
    { el: "#stage-card .card-head", title: "画面上方这一排",
      body: "「录制画面」是录制时的样子，「当前画面」是窗口现在的样子，执行后点运行记录还会多出「运行截图」。"
        + "流程用到好几个窗口时，旁边可以切换显示哪个窗口。右边「截图」截一张窗口现在的样子；「框锚点」在画面上拖一块不会变的区域，"
        + "程序靠它认出页面。录制画面截错了，点「截图」旁边的 ▾。" },
    { el: "#canvas-area", title: "画面：每一步录制时的样子",
      body: "选中哪一步，就显示那一步动作之前的画面，编号标记是点击位置，可以直接拖。蓝色虚线框是页面锚点，程序靠它认出「现在在哪个页面」；橙色框是按图找的目标图，紫色框是按文字找的字，界面变了也能找到它再点。",
      before: () => setTab("step") },
    { el: "#panel", title: "参数、流程设置、运行日志",
      body: "输入和发送步骤执行前会核对「所在页面」，对不上就停下，宁可不发也不发错。说明藏在 ⓘ 里，不常用的选项在「更多」里。空跑 / 执行的进度和每一步截图在「运行」里。",
      before: () => { if (S.flow?.steps.length && S.selected < 0) select(0); setTab("step"); } },
    { el: "#nav-audit", title: "事后回看",
      body: "每一步都留了截图和记录；审计页按每次运行分组，失败和可疑的排在前面，按 1 / 2 标记就行。" },
    { el: "#btn-settings", title: "设置都在齿轮里",
      body: `深色 / 浅色外观、快捷键、录制与执行的细节都在这里。录制开关现在是 ${rec}，想换就在「快捷键」里直接按下新的组合键；跟其他软件或系统冲突会当场提示。` },
    { el: "#btn-panic", title: "随时可以停",
      body: `点「急停」或在任何窗口里按 <kbd>${escapeHtml(prettyKey(S.hotkey) || "急停热键")}</kbd> 立刻中止。执行时你一动鼠标或键盘，它也会自己停下来。` },
  ], "cw.tour.editor", () => setTab(S.selected >= 0 ? "step" : S.tab));
}

// 引导、空状态里显示的录制快捷键
function recKbd() {
  return `<kbd>${escapeHtml(prettyKey(S.recHotkey) || "Alt+R")}</kbd>`;
}
Commands.on("page.tour", () => { S.flow?.steps[S.selected]?.action === "read" ? startMonitorTour() : startTour(); return ""; });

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
  // 审计页「去修改」带过来的：直接打开那个流程、选中出问题的那一步
  const q = new URLSearchParams(location.search);
  const linked = fromLegacy(q.get("flow") || q.get("macro"));
  if (!linked && !q.has("new")) return location.replace("/persona?home=1");
  await attempt(() => loadList(linked));
  if (q.get("step") && S.flow) {
    const i = S.flow.steps.findIndex((s) => s.id === q.get("step"));
    if (i >= 0) select(i);
  }
  if (q.has("new")) {
    S.newApp = q.get("app");  // 在某个应用里「录一个新流程」：建在这个应用下
    quickStart();
  } else if (q.get("dry") && S.flow) {
    run(true);  // 应用首页卡片上的「空跑」
  }
  if (!Tour.seen("cw.tour.editor")) startTour();
})();
