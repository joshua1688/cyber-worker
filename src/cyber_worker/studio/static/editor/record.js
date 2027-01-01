// 工作流编辑页：录制：开始 / 停下、录制 ▾ 菜单（录制延迟、替换还是接在后面）、录完收结果
"use strict";

// 录制
$("#btn-record-menu").addEventListener("click", (e) => {
  e.stopPropagation();
  const menu = $("#record-menu");
  menu.hidden = !menu.hidden;
  if (!menu.hidden) {
    const hk = prettyKey(S.recHotkey);
    $("#rec-menu-hotkey").innerHTML = hk ? `<kbd>${escapeHtml(hk)}</kbd> 在任何窗口开始 / 停止` : "";
  }
});
$("#rec-menu-more").addEventListener("click", () => {
  $("#record-menu").hidden = true;
  Settings.open("run");
});

// 「重新录制时」二选一：替换旧步骤 / 接在后面
let recordAppend = false;
function setAppendMode(append) {
  recordAppend = !!append;
  $$("#opt-mode button").forEach((b) => {
    const on = (b.dataset.v === "append") === recordAppend;
    b.classList.toggle("on", on);
    b.setAttribute("aria-checked", on);
  });
  $("#opt-mode-hint").textContent = recordAppend ? "新步骤接在最后一步后面" : "旧步骤按 Ctrl+Z 能找回";
}
document.addEventListener("click", (e) => {
  if (clickedOutside(e, "#record-group")) $("#record-menu").hidden = true;
});

const startRecording = () => singleFlight("editor.record", startNow);
async function startNow() {
  if (!(await ensureSaved())) return;
  // 先清空再发请求：录制线程推送的步骤可能比这个请求的响应先到
  S.recSteps = [];
  const ok = await attempt(() => api("POST", "/api/record/start",
    { workflow_id: S.id, record_delays: $("#opt-delays").checked, record_append: recordAppend }));
  // 推送的「开始录制」事件可能比响应先到，那边已经提示过了就不再重复
  if (ok && !S.recording) {
    S.recording = true;
    render();
    toast(recStartHint(), "info");
  }
}

function recStartHint() {
  const hk = prettyKey(S.recHotkey);
  return hk ? `开始录制：到目标窗口里像平时一样操作，做完按 ${hk} 停止，不用切回来`
    : "开始录制：到目标窗口里像平时一样操作，做完回来点「停止」";
}

async function stopRecording() {
  S.stopping = true;  // 停止要等好几秒：先让人看到已经在停了
  renderStatus();
  const d = await attempt(() => api("POST", "/api/record/stop"));
  S.stopping = false;
  if (d) await handleRecordDone(d);
  else {
    S.recording = false;
    S.recSteps = [];
    render();
  }
}

async function handleRecordDone(d) {
  if (d.rec_id && S.seenRecIds.has(d.rec_id)) return; // 同一次录制的结果已经处理过
  if (d.rec_id) S.seenRecIds.add(d.rec_id);
  S.recording = false;
  S.stopping = false;
  S.recSteps = [];
  if (d.id !== S.id) return render(); // 录的是别的工作流（比如切走了）：不覆盖当前画面
  // 替换掉了旧步骤：旧的放进撤销历史，Ctrl+Z 就回来
  if (d.replaced && S.workflow) {
    S.undo.push(JSON.stringify(S.workflow));
    S.redo = [];
  }
  applyDetail(d);
  // 告诉用户替他自动做了什么
  const done = [`录入 ${d.added} 步`];
  if (d.replaced) done.push(`替换了原来的 ${d.replaced} 步（Ctrl+Z 恢复）`);
  if (d.auto_targets) done.push(`${d.auto_targets} 次点击会按图找`);
  if (d.auto_texts) done.push(`${d.auto_texts} 次会按文字找`);
  if (d.auto_send) {
    const i = S.workflow.steps.findIndex((s) => s.id === d.auto_send);
    done.push(`第 ${actionNo(S.workflow.steps, i)} 步标为「发送」`);
  }
  if (d.auto_anchor) {
    const fresh = d.auto_anchor.pages.filter((p) => !(d.auto_anchor.reused || []).includes(p));
    if (d.auto_anchor.reused?.length) done.push(`沿用页面「${d.auto_anchor.reused.join("、")}」`);
    if (fresh.length) done.push(`自动生成页面「${fresh.join("、")}」`);
    if (d.auto_anchor.steps.length) done.push(`${d.auto_anchor.steps.length} 步会先核对页面`);
    S.win = d.last_win || null; // 录制结束时所在的窗口，自动选的锚点多半就在这里
    S.frame = "reference"; // 录完看录制画面：点哪一步就显示那一步录制时的样子（没有就退回当前画面）
    await showFrame();
  } else {
    const pages = Object.keys(S.detail.pages || {});
    if (pages.length === 1) await autoAssignPage(pages[0]);
    await showFrame(); // 参考图可能换成了这一遍录的
  }
  if (d.dropped_pages?.length) done.push(`收起了没有步骤再用的页面「${d.dropped_pages.join("、")}」`);
  toast(done.join(" · "));
  const imeAt = S.workflow.steps.findIndex((s) => s.typed_with_ime);
  if (imeAt >= 0) {
    select(imeAt);
    toast(`第 ${actionNo(S.workflow.steps, imeAt)} 步是用中文输入法打的，只录到了按键，请在右边填上实际要输入的文字`, true);
    setTimeout(() => $("#pane-step [data-f=text]")?.select(), 50);
  }
  // 没能自动选出锚点的输入 / 发送步骤：选中第一步，右边就是修复按钮
  const missAt = S.workflow.steps.findIndex((s) => d.auto_anchor?.missing?.includes(s.id) && !s.expected_page);
  if (imeAt < 0 && missAt >= 0) {
    select(missAt);
    toast(`第 ${actionNo(S.workflow.steps, missAt)} 步没能自动设好「在哪个画面执行」：在右边点「自动选一个」，或「我自己框」`, true);
  }
  if (!Object.keys(localProblems()).length) toast("录好了，已自动保存。点上面的「空跑」先跑一遍看看");
}
Commands.on("editor.record", () => {
  S.recording ? stopRecording() : S.workflow ? startRecording() : quickStart();  // 新建要等你点窗口：不等它
  return "";
});

// 「录制延迟」「重新录制时」：▾ 菜单里和设置里是同一个设置，改了记进配置
document.addEventListener("settings", (e) => {
  $("#opt-delays").checked = e.detail.record_delays;
  setAppendMode(e.detail.record_append);
});
