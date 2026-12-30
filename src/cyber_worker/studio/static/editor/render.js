// 工作流编辑页：整页重画、右边三个标签页切换
"use strict";

function setTab(tab) {
  S.tab = tab;
  renderTabs();
  if (tab === "run") loadAuto();
}

// ---------------- 渲染 ----------------

function render() {
  const has = !!S.workflow;
  if (S.id && S.dirty !== S.reportedDirty) reportCurrent();
  renderWinSeg(); // 增删步骤后用到的窗口可能变了
  const busy = S.recording;
  $("#btn-add").disabled = !has || busy;
  $("#btn-record").disabled = picking;
  $("#btn-record-menu").disabled = !has || busy;
  $("#btn-capture").disabled = $("#btn-capture-menu").disabled = $("#btn-anchor-mode").disabled = !has || busy;
  $("#btn-undo").disabled = !S.undo.length || busy;
  $("#btn-redo").disabled = !S.redo.length || busy;
  $("#btn-delete").disabled = !has || (!S.checked.size && S.selected < 0) || busy;
  $("#btn-dry").disabled = $("#btn-run").disabled = !has || busy || !!S.running;
  renderRunBusy();
  $("#steps-card").classList.toggle("has-checked", S.checked.size > 0);
  renderPickerTrigger();
  renderSteps();
  renderTotal();
  renderTabs();
  renderStepPane();
  renderWorkflowPane();
  renderVars();
  renderStatus();
  syncStage();
}

function renderTabs() {
  $$(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === S.tab));
  ["step", "workflow", "run"].forEach((t) => ($(`#pane-${t}`).hidden = S.tab !== t));
  $("#tab-run").innerHTML = `${icon("play")}运行${S.running ? `<span class="dot-live"></span>` : ""}`;
}
$$(".tabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
