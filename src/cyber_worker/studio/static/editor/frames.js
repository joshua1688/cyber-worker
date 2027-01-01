// 工作流编辑页：画布上的画面：录制画面 / 当前画面 / 运行截图、切窗口、截图
"use strict";

const stage = new Stage($("#canvas"), {
  onMove: (i, x, y, which) =>
    mutate((sc) => Object.assign(sc.steps[i], which === "end" ? { x2: x, y2: y } : { x, y })),
  onSelect: (i) => select(i),
  onRegion: (r) => {
    if (S.regionFor === "target") return saveTarget(r);
    if (S.regionFor === "textRegion") return setTextRegion(r);
    if (S.regionFor === "readRegion") return setReadRegion(r);
    if (S.regionFor === "signal") return setSignal(r);
    if (S.regionFor === "condRegion") return setCondRegion(r);
    $("#anchor-form").hidden = false;
    $("#anchor-hint").textContent = `已框选 ${r.w}×${r.h} 的区域，回车保存（名字可以不改）：`;
    const input = $("#anchor-page");
    if (!input.value) input.value = nextPageName();
    input.focus();
    input.select();
  },
  onHover: (pt) => ($("#coord").textContent = pt ? `x ${pt.x.toFixed(1)}  y ${pt.y.toFixed(1)}` : ""),
  onPickText: (box) => pickText(box),
});
document.addEventListener("themechange", () => stage.draw());

// 选中的步骤录制时的画面（这一步在画面上显示的窗口里才算）
function stepShot() {
  const s = S.workflow?.steps[S.selected];
  return s && (s.win || null) === S.win ? S.detail?.shots?.[s.id] : undefined;
}

// 当前窗口的参考图 / 最新截图（没有就是 undefined）。选中的步骤有录制时的画面，「参考图」就显示它
function frameOf(kind) {
  if (kind === "reference" && stepShot()) return stepShot();
  return S.detail?.frames[kind]?.[S.win || "main"];
}

// 框锚点 / 目标图时告诉服务端画面上是哪一张
function frameParams() {
  if (S.frame === "reference" && stepShot()) return { frame: "step", step_id: S.workflow.steps[S.selected].id };
  return { frame: S.frame === "reference" ? "reference" : "latest", win: S.win };
}

// 切换画面上显示的窗口。选中步骤时自动切到它所在的窗口；这个窗口没有当前这种画面就换另一种
function setWin(win, redraw = true) {
  win = win || null;
  if (win === S.win) return;
  S.win = win;
  if (S.frame === "shot" && (S.shot?.win || null) !== win) S.frame = "reference";
  if (redraw) showFrame();
}

// 只列步骤用到的窗口（以前录过、现在没有步骤在用的不列），再加上画面上正显示的那个；不到两个就不显示
function renderWinSeg() {
  const used = new Set([...(S.workflow?.steps || []).map((s) => s.win || null), S.win]);
  const keys = [null, ...Object.keys(S.workflow?.windows || {})].filter((k) => used.has(k));
  const seg = $("#win-seg");
  seg.hidden = keys.length < 2;
  if (seg.hidden) return;
  seg.innerHTML = keys.map((k) => `<button type="button" data-ui="view" data-win="${k ?? ""}" class="${(k || null) === S.win ? "on" : ""}"
      title="${escapeHtml(windowLabel(k))}">${escapeHtml(windowLabel(k))}</button>`).join("");
}

async function showFrame() {
  // 这个窗口没有当前这种画面（比如聊天窗口只截过「最新截图」）：换另一种
  const other = S.frame === "reference" ? "latest" : "reference";
  if (S.frame !== "shot" && !frameOf(S.frame) && frameOf(other)) S.frame = other;
  // 选中的是延迟：不操作任何窗口，不显示画面（显示了反而像在哪里做了什么）
  const sel = S.workflow?.steps[S.selected];
  const idle = sel?.action === "wait" && S.frame !== "shot";
  const f = idle ? undefined : S.frame === "shot" ? S.shot : frameOf(S.frame);
  const scale = S.frame === "shot" ? (S.workflow?.windows?.[S.shot?.win]?.scale ?? S.workflow?.window.scale) : f?.scale;
  $$("#frame-seg button").forEach((b) => {
    b.classList.toggle("on", b.dataset.frame === S.frame);
    if (b.dataset.frame === "shot") b.hidden = !S.shot;
    if (b.dataset.frame === "latest") b.disabled = !frameOf("latest");
    if (b.dataset.frame === "reference") b.disabled = !frameOf("reference");
  });
  renderWinSeg();
  $("#canvas-empty").innerHTML = idle ? `延迟：等 ${escapeHtml(String(sel.seconds))} 秒，不操作窗口，没有画面`
    : `「${escapeHtml(windowLabel(S.win))}」还没有画面<br>打开这个窗口，再点右上角的「截图」`;
  const shot = S.frame === "reference" && f && f === stepShot();
  $("#frame-note").textContent = shot ? `第 ${actionNo(S.workflow.steps, S.selected)} 步录制时的画面`
    : sel?.action === "wait_page" && f ? `等待页面「${sel.page}」：高亮的是它的锚点`
    : S.frame === "reference" && f ? `「${windowLabel(S.win)}」录制时的画面` : "";
  $("#canvas-empty").hidden = !!f;
  $("#canvas").hidden = !f;
  if (f?.url !== S.shownUrl) {  // 同一张图不重新加载（连着几步共用一张画面时）
    S.shownUrl = f?.url;
    await stage.setFrame(f?.url, scale).catch(() => toast("画面加载失败：图片可能被删了，点「截图」重新截一张", true));
  }
  syncStage();
}

// 画面上显示的是哪个窗口：参考图是主窗口；最新截图记着自己是哪个窗口；运行截图跟着对应步骤
function frameWin() {
  return S.frame === "shot" ? S.shot?.win || null : S.win;
}

function syncStage() {
  if (!S.workflow) return stage.setData([], {}, -1);
  const sel = S.workflow.steps[S.selected];
  stage.readBlocks = sel?.action === "read" && S.readPreview?.id === sel.id ? S.readPreview.blocks : null;
  const a = S.workflow.auto;  // 自动运行的提示框（橙色）：选中「监控」步骤、或者正在点红点时画出来
  stage.signal = a?.when === "signal" && a.signal && (sel?.action === "read" || S.regionFor === "signal")
    ? { ...a.signal, win: a.signal_win || null } : null;
  stage.setData([...S.workflow.steps, ...S.recSteps], S.detail?.pages, S.selected, frameWin());
  syncTexts();
}

// 画面
$("#frame-seg").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-frame]");
  if (!b || b.disabled) return;
  S.frame = b.dataset.frame;
  showFrame();
});
$("#win-seg").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-win]");
  if (b) setWin(b.dataset.win);
});
// 截图旁的 ▾：截一张 / 替换录制画面（录错了时用，只在「录制画面」上能点）
$("#btn-capture-menu").addEventListener("click", (e) => {
  e.stopPropagation();
  const menu = $("#capture-menu");
  menu.hidden = !menu.hidden;
  if (menu.hidden) return;
  const can = S.frame === "reference" && !!frameOf("reference");
  $("#cap-replace").disabled = !can;
  $("#cap-replace-title").textContent = can && stepShot()
    ? `替换第 ${actionNo(S.workflow.steps, S.selected)} 步的录制画面` : "替换录制画面";
  $("#cap-replace-hint").textContent = can ? "录错时用，可撤销" : "先切到录制画面";
});
// 截图（▾ 里的「截一张」「替换录制画面」也是它）
Commands.on("editor.capture", ({ replace } = {}) => {
  if (!S.workflow) throw new Error("编辑器里还没打开工作流");
  $("#capture-menu").hidden = true;
  capture(!!replace);
  return "";
});
document.addEventListener("click", (e) => {
  if (clickedOutside(e, "#capture-group")) $("#capture-menu").hidden = true;
});

// 截一张窗口现在的样子。replace：用它换掉画布上那张录制画面（录错了的时候），否则只更新「当前画面」并切过去
const capture = (replace) => singleFlight(`editor.capture ${!!replace}`, () => captureNow(replace));
async function captureNow(replace) {
  if (!(await ensureSaved())) return;
  const params = new URLSearchParams();
  if (S.win) params.set("win", S.win);
  if (replace) {
    params.set("replace", "true");
    if (stepShot()) params.set("step_id", S.workflow.steps[S.selected].id);
  }
  const before = JSON.stringify(S.workflow);
  const d = await attempt(() => api("POST", `/api/workflows/${S.id}/capture?${params}`));
  if (!d) return;
  if (replace) {  // 换的只是图片路径，撤销就换回原来那张
    S.undo.push(before);
    S.redo = [];
  }
  const keep = S.selected;
  applyDetail(d);
  S.selected = keep < S.workflow.steps.length ? keep : -1;
  if (!replace) S.frame = "latest";
  await showFrame();
  render();
  const ids = d.replaced_steps || [];
  toast(!replace ? "已截图，画面切到「当前画面」"
    : ids.length ? `已更新第 ${numRanges(ids.map((id) => actionNo(S.workflow.steps, S.workflow.steps.findIndex((s) => s.id === id))))} 步的录制画面（Ctrl+Z 换回原来的）`
    : `已更新「${windowLabel(S.win)}」的录制画面（Ctrl+Z 换回原来的）`);
}
