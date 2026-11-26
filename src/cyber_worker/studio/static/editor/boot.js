// 流程编辑页：快捷键、实时事件、启动
"use strict";

// 快捷键
document.addEventListener("keydown", (e) => {
  if (Tour.els) return;
  if (e.key === "Escape" && !($("#step-menu").hidden && $("#step-submenu").hidden)) {
    closeStepMenus();
    return;
  }
  // 「＋」「录制 ▾」「截图 ▾」下拉开着：Esc 先关它（和右键菜单、流程选择器一样），不去动选中的步骤
  const drops = ["#add-menu", "#record-menu", "#capture-menu"].filter((m) => !$(m).hidden);
  if (e.key === "Escape" && drops.length) {
    drops.forEach((m) => { $(m).hidden = true; });
    $("#btn-add").setAttribute("aria-expanded", false);
    return;
  }
  const typing = e.target.matches("input, textarea, select");
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (S.flow) ensureSaved().then((ok) => ok && toast("已保存"));
    return;
  }
  if (mod && e.key === "Enter") {
    // 执行会真的发送：和点按钮一样，第一下只是准备（按钮变红写着「确认执行」），4 秒内再按一下才执行。没有全局快捷键
    e.preventDefault();
    const b = $("#btn-run");
    if (!b.disabled) b.click();
    return;
  }
  if (typing || $("#new-dialog").open) return;
  if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); }
  else if (mod && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); }
  else if (mod && e.key.toLowerCase() === "d" && S.selected >= 0) { e.preventDefault(); duplicateStep(S.selected); }
  else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); deleteSteps(); }
  else if (e.key === "ArrowDown" && S.flow) { e.preventDefault(); select(Math.min(S.selected + 1, S.flow.steps.length - 1)); }
  else if (e.key === "ArrowUp" && S.flow) { e.preventDefault(); select(Math.max(S.selected - 1, 0)); }
  else if (e.key === "Escape") { if (S.anchorMode) setAnchorMode(false); else if (!cancelPickText()) select(-1); }
});

window.addEventListener("beforeunload", (e) => {
  if (S.dirty) e.preventDefault();
});
// 关掉页面时撤回「有没保存的修改」，不然空跑快捷键会一直交给这个已经不在的页面
window.addEventListener("pagehide", () => {
  if (!S.dirty) return;
  const body = new Blob([JSON.stringify(currentBody(false))], { type: "application/json" });
  navigator.sendBeacon("/api/current", body);
});

// 执行中定期跟服务端对一次状态：万一「完成」事件在断线时丢了，按钮也不会一直灰着
let runWatch = null;
function watchRun() {
  clearInterval(runWatch);
  runWatch = setInterval(syncStatus, 3000);
}
async function syncStatus() {
  const st = await api("GET", "/api/status").catch(() => null);
  if (!st) return;
  S.hotkey = st.panic_hotkey;
  S.recHotkey = st.record_hotkey;
  S.dryHotkey = st.dry_run_hotkey;
  const wasRecording = S.recording;
  S.recording = !!st.recording;
  S.stopping = !!st.stopping;
  if (S.running && !st.busy) S.running = false;
  if (!S.running) clearInterval(runWatch);
  if (wasRecording !== S.recording || !S.running) render();
}

$("#btn-cancel-run").addEventListener("click", async () => {
  const r = await attempt(() => api("POST", "/api/panic"));
  if (r) toast("已取消", "info");
  syncStatus();
});

// 实时事件
connectEvents((ev) => {
  if (ev.type === "record") {
    S.recSteps = ev.steps;
    renderSteps();
    syncStage();
  } else if (ev.type === "record_state") {
    const started = ev.recording && !S.recording;
    S.recording = ev.recording;
    S.stopping = !!ev.stopping;  // 按了快捷键停止：在保存录到的步骤
    if (started) {
      S.recSteps = [];
      if (ev.flow_id === S.id) toast(recStartHint(), "info");
    }
    render();
  } else if (ev.type === "record_done") {
    handleRecordDone(ev);
  } else if (ev.type === "toast") {
    toast(ev.text, ev.kind || !!ev.error);
  } else if (ev.type === "hotkeys") {
    applyHotkeys(ev.items);
  } else if (ev.type === "settings") {
    Settings.applyRemote(ev);
  } else if (ev.type === "monitor_run" && ofThisFlow(ev.key)) {
    loadAuto();
  } else if (ev.type === "monitor_state" && ofThisFlow(ev.key) && S.auto) {
    const t = ev.key.split("#")[1] || "";
    if (ev.state) S.auto.states = { ...S.auto.states, [t]: ev.state };
    else delete S.auto.states?.[t];
    renderAuto();
  } else if (ev.type === "run_wait" && ev.flow_id === S.id) {
    if (S.running === "waiting") onRunWait(ev);
  } else if (ev.type === "dry_run_request" && ev.page === PAGE_ID && ev.flow_id === S.id) {
    run(true); // 按了空跑快捷键、这里有没保存的修改：和点「空跑」一样，先写回再跑
  } else if (ev.type === "run_state" && ev.flow_id === S.id) {
    if (ev.state === "queued") {
      S.running = "waiting";
      S.idleSec = ev.idle_sec ?? 2;
      stopCountdown();
      S.runMarks = {};
      S.runBad = null;
      S.tab = "run";
      $("#run-log").innerHTML = "";
      watchRun();
    } else if (ev.state === "running") {
      S.running = "running";
    } else {
      S.running = false;
      const { text, kind } = runOutcome(ev, S.runBad);
      // 提示只说一句发生了什么；怎么修、截图在审计页（「看详情」直接打开这次运行）。
      // 急停：按下急停时已经提示过「已急停」，这里不再弹一条
      if (ev.status !== "cancelled") toast(text, kind);
      const bad = S.runBad;
      const more = bad ? `<a class="link" href="/audit?day=${bad.at.slice(0, 10)}&run=${encodeURIComponent(bad.run_id)}">看详情 ›</a>` : "";
      $("#run-log").insertAdjacentHTML("beforeend",
        `<li class="summary-row"><span class="st ${{ error: "failed", info: "stop" }[kind] || "ok"}">${escapeHtml(text)}</span>${more}</li>`);
      pickUpLearnedLooks();
    }
    render();
  } else if (ev.type === "run_entry" && ev.flow_id === S.id) {
    const en = ev.entry;
    // 你动了鼠标或键盘被打断：记成「中止」，但流程没毛病，和急停一样显示成灰色的「已停下」
    const st = userStop(en) ? "stop" : en.status;
    S.runMarks[en.step_id] = st;
    if (en.status === "failed" || en.status === "aborted") S.runBad = en;
    $("#run-log .summary-row.muted")?.remove();
    const ico = { ok: "check", skipped: "skip", aborted: "x", failed: "x", cancelled: "stop", stop: "stop" }[st] || "info";
    $("#run-log").insertAdjacentHTML("beforeend",
      `<li ${en.screenshot_url ? `data-url="${en.screenshot_url}"` : ""} data-step="${escapeHtml(en.step_id)}" title="${en.screenshot_url ? "点击查看截图" : ""}">
        <span class="st ${st}">${icon(ico)}</span>
        <span class="st ${st}">${st === "stop" ? "已停下" : STATUS_TEXT[st] || st}</span>
        <span class="detail" title="${escapeHtml(cleanDetail(en.detail))}">${escapeHtml(stepLabel(en.step_id, en.action))}${en.detail && st !== "cancelled" ? " · " + escapeHtml(human(en.detail)) : ""}</span>
        <span class="muted">${en.page_score != null ? `页面 ${en.page_score.toFixed(2)}` : ""}</span>
      </li>`);
    renderSteps();
  }
}, onReconnect);

// 页面旧了也不自动刷新的时候：有没保存的修改、能撤销的历史，或正在录制 / 执行 / 框选
Build.canReload = () => !S.dirty && !S.undo.length && !S.redo.length && !S.recording && !S.running && !S.anchorMode;
Build.beforeReload = () => ensureSaved();

// 执行时可能自动记住了按钮的新样子（写进了流程文件的 target.alt）：页面上的流程跟着更新，
// 不然下次自动保存会用页面上的旧内容把它盖掉。有没保存的修改就只把 alt 合进来，修改照样留着
async function pickUpLearnedLooks() {
  const id = S.id;
  const d = await api("GET", `/api/flows/${id}/detail`).catch(() => null);
  if (!d || id !== S.id) return;
  const fresh = new Map(d.flow.steps.map((s) => [s.id, s.target]));
  const changed = S.flow.steps.filter((s) => {
    const t = fresh.get(s.id);
    return s.target && t && t.image === s.target.image && t.alt !== s.target.alt;
  });
  if (!changed.length) return;
  if (!S.dirty) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep < S.flow.steps.length ? keep : -1;
    render();
  } else {
    changed.forEach((s) => (s.target.alt = fresh.get(s.id).alt));
    scheduleSave();
  }
}

// 连上（包括 studio 重启后自动重连）：断线期间的事件都丢了，跟服务端对一次，屏幕上的流程以文件为准
async function onReconnect() {
  await syncStatus();
  if (!S.id || S.dirty || S.recording) return;  // 有没保存的修改就不覆盖
  const d = await api("GET", `/api/flows/${S.id}/detail`).catch(() => null);
  if (d && !S.dirty) applyDetail(d);
}

// 快捷键在设置里改了（这个页面或别的页面）：按钮、状态栏、引导里的提示跟着换
function applyHotkeys(items) {
  const by = Object.fromEntries(items.map((it) => [it.name, it.combo]));
  S.recHotkey = by.record ?? S.recHotkey;
  S.dryHotkey = by.dry_run ?? S.dryHotkey;
  S.hotkey = by.panic ?? S.hotkey;
  render();
}
document.addEventListener("hotkeys", (e) => applyHotkeys(e.detail.items));

// 「录制延迟」「重新录制时」：▾ 菜单里和设置里是同一个设置，改了记进配置
document.addEventListener("settings", (e) => {
  $("#opt-delays").checked = e.detail.record_delays;
  setAppendMode(e.detail.record_append);
});
$("#opt-delays").addEventListener("change", (e) => Settings.update({ record_delays: e.target.checked }));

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
$("#btn-tour").addEventListener("click", () => (S.flow?.steps[S.selected]?.action === "read" ? startMonitorTour() : startTour()));

// 「监控」这一步的新手引导：第一次选中它时自动开始。每张只有标题、一句话、一张小图
function startMonitorTour() {
  Tour.start([
    { el: "#pane-step [data-read-region]", title: "监控区域", body: "在画面上框住会出新内容的地方", pic: Pics.area() },
    { el: '#pane-step [data-auto-when="signal"]', title: "触发方式", body: "选「画面变化」就行", pic: Pics.when() },
  ], "cw.tour.monitor");
}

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
