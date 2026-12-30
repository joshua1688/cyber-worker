// 工作流编辑页：快捷键、服务端推来的事件、断线重连后对一次、离开页面
"use strict";

// 快捷键
document.addEventListener("keydown", (e) => {
  if (Tour.els) return;
  if (e.key === "Escape" && !($("#step-menu").hidden && $("#step-submenu").hidden)) {
    closeStepMenus();
    return;
  }
  // 「＋」「录制 ▾」「截图 ▾」下拉开着：Esc 先关它（和右键菜单、工作流选择器一样），不去动选中的步骤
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
    if (S.workflow) ensureSaved().then((ok) => ok && toast("已保存"));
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
  else if (e.key === "ArrowDown" && S.workflow) { e.preventDefault(); select(Math.min(S.selected + 1, S.workflow.steps.length - 1)); }
  else if (e.key === "ArrowUp" && S.workflow) { e.preventDefault(); select(Math.max(S.selected - 1, 0)); }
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
      if (ev.workflow_id === S.id) toast(recStartHint(), "info");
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
  } else if (ev.type === "monitor_run" && ofThisWorkflow(ev.key)) {
    loadAuto();
  } else if (ev.type === "monitor_state" && ofThisWorkflow(ev.key) && S.auto) {
    const t = ev.key.split("#")[1] || "";
    if (ev.state) S.auto.states = { ...S.auto.states, [t]: ev.state };
    else delete S.auto.states?.[t];
    renderAuto();
  } else if (ev.type === "run_wait" && ev.workflow_id === S.id) {
    if (S.running === "waiting") onRunWait(ev);
  } else if (ev.type === "dry_run_request" && ev.page === PAGE_ID && ev.workflow_id === S.id) {
    run(true); // 按了空跑快捷键、这里有没保存的修改：和点「空跑」一样，先写回再跑
  } else if (ev.type === "run_state" && ev.workflow_id === S.id) {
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
  } else if (ev.type === "run_entry" && ev.workflow_id === S.id) {
    const en = ev.entry;
    // 你动了鼠标或键盘被打断：记成「中止」，但工作流没毛病，和急停一样显示成灰色的「已停下」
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

// 执行时可能自动记住了按钮的新样子（写进了工作流文件的 target.alt）：页面上的工作流跟着更新，
// 不然下次自动保存会用页面上的旧内容把它盖掉。有没保存的修改就只把 alt 合进来，修改照样留着
async function pickUpLearnedLooks() {
  const id = S.id;
  const d = await api("GET", `/api/workflows/${id}/detail`).catch(() => null);
  if (!d || id !== S.id) return;
  const fresh = new Map(d.workflow.steps.map((s) => [s.id, s.target]));
  const changed = S.workflow.steps.filter((s) => {
    const t = fresh.get(s.id);
    return s.target && t && t.image === s.target.image && t.alt !== s.target.alt;
  });
  if (!changed.length) return;
  if (!S.dirty) {
    const keep = S.selected;
    applyDetail(d);
    S.selected = keep < S.workflow.steps.length ? keep : -1;
    render();
  } else {
    changed.forEach((s) => (s.target.alt = fresh.get(s.id).alt));
    scheduleSave();
  }
}

// 连上（包括 studio 重启后自动重连）：断线期间的事件都丢了，跟服务端对一次，屏幕上的工作流以文件为准
async function onReconnect() {
  await syncStatus();
  if (!S.id || S.dirty || S.recording) return;  // 有没保存的修改就不覆盖
  const d = await api("GET", `/api/workflows/${S.id}/detail`).catch(() => null);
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
