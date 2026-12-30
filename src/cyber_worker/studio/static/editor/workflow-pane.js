// 工作流编辑页：右边「工作流设置」标签页：名字、说明、变量说明，删除这个工作流
"use strict";

function renderWorkflowPane() {
  const pane = $("#pane-workflow");
  const sc = S.workflow;
  if (!sc) {
    pane.innerHTML = `<p class="muted">还没有工作流。</p>`;
    return;
  }
  const pages = S.detail?.pages || {};
  const anchors = Object.entries(pages).flatMap(([page, list]) => list.map((a, i) => `
    <div class="anchor-card">
      <div class="thumb"><img src="${a.url}" alt="${escapeHtml(page)}"></div>
      <div class="row"><b>${escapeHtml(page)}</b><span class="muted">#${i + 1}</span></div>
      <div class="row"><span class="muted">${a.w}×${a.h} @ (${a.x}, ${a.y})</span>
        <button class="icon-btn" data-ui="input" data-del-anchor="${escapeHtml(page)}" data-index="${i}" title="删除锚点">${icon("trash")}</button></div>
    </div>`)).join("");
  pane.innerHTML = `
    <div class="section-title">${icon("page")}基本信息</div>
    <div class="fields">
      ${field("工作流名", `<input type="text" class="input" data-s="name" value="${escapeHtml(sc.name)}">`)}
      ${field("说明", `<input type="text" class="input" data-s="description" value="${escapeHtml(sc.description || "")}" placeholder="一句话说它是做什么的，比如：在群里发一条消息">`, "显示在应用首页的卡片上")}
      ${field("程序", `<input type="text" class="input" data-s="app" value="${escapeHtml(sc.window.app)}">`)}
      ${field("窗口标题", `<input type="text" class="input" data-s="title" value="${escapeHtml(sc.window.title || "")}" placeholder="可选">`, "同一程序有多个窗口时用")}
      ${field("窗口尺寸", `${sc.window.width} × ${sc.window.height}<span class="muted">（缩放 ${sc.window.scale}）</span>`, "坐标都相对这个尺寸；要换尺寸请新建工作流")}
      ${field("变量", `<input type="text" class="input" data-s="variables" value="${escapeHtml(sc.variables.join(", "))}" placeholder="comment_draft" style="flex:1">`, "逗号分隔；在文本里写 {变量名} 使用")}
      ${sc.variables.map((v) => field(`<span class="var-name">{${escapeHtml(v)}}</span>`,
        `<input type="text" class="input" data-s="note:${escapeHtml(v)}" value="${escapeHtml(sc.variable_notes?.[v] || "")}" placeholder="该填什么，比如：群的名字，和 QQ 里显示的一样" style="flex:1">`,
        "以后模型用这个工作流时，照这句话来填这个变量")).join("")}
    </div>
    <div class="section-title" style="margin-top:22px">${icon("scan")}页面锚点</div>
    ${anchors ? `<div class="anchors">${anchors}</div>`
      : `<div class="callout">${icon("info")}<span>还没有锚点。让目标窗口停在要校验的页面，点画面右上角的「截图」，再点旁边的「框锚点」。</span></div>`}
    <div class="danger-zone">
      <span><b>删除这个工作流</b><small>连同它的锚点、目标图和截图一起删除，不能恢复</small></span>
      <button type="button" class="btn danger-ghost sm" id="btn-delete-workflow" data-command="workflow.delete">${icon("trash")}删除</button>
    </div>`;
}

// 工作流设置
$("#pane-workflow").addEventListener("change", (e) => {
  const el = e.target;
  const name = el.dataset.s;
  if (!name) return;
  mutate((sc) => {
    if (name === "name") sc.name = el.value.trim();
    if (name === "description") sc.description = el.value.trim();
    if (name === "app") sc.window.app = el.value.trim();
    if (name === "title") sc.window.title = el.value.trim() || null;
    if (name === "variables") {
      sc.variables = el.value.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean);
      // 删掉的变量，说明也一起删
      sc.variable_notes = Object.fromEntries(Object.entries(sc.variable_notes || {}).filter(([k]) => sc.variables.includes(k)));
    }
    if (name.startsWith("note:")) {
      const notes = { ...(sc.variable_notes || {}) }, key = name.slice(5), text = el.value.trim();
      if (text) notes[key] = text;
      else delete notes[key];
      sc.variable_notes = notes;
    }
  });
});
$("#pane-workflow").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del-anchor]");
  if (del) {
    if (!(await ensureSaved())) return;
    const d = await attempt(() => api("DELETE", `/api/workflows/${S.id}/anchors/${del.dataset.delAnchor}/${del.dataset.index}`));
    if (d) applyDetail(d);
  }
});

// 删除工作流（在「工作流设置」最下面，点两次确认）：编辑器里删的是开着的这个（草稿也能删）；助手说的在后台按名字删
Commands.on("workflow.delete", async () => {  // 点一下就删（挪进回收站），提示里能撤销
  if (!S.id) throw new Error("编辑器里还没打开工作流");
  clearTimeout(saveTimer);
  await ensureSaved();  // 没存的改动先存上：撤销回来的就是删之前的样子
  const id = S.id, { platform } = S.list.find((s) => s.id === id) || {};
  const got = id.startsWith("_draft/") ? (await api("DELETE", `/api/workflows/${id}/detail`), {}) : await Commands.call("workflow.delete", { id });
  S.id = null;
  S.dirty = false;
  try { ["workflow", "flow", "macro"].forEach((k) => localStorage.removeItem(`cw.${k}`)); } catch {}
  await api("POST", "/api/current", currentBody()).catch(() => {});  // 空跑快捷键别再对着删掉的这个
  // 回到这个应用的首页；它没有别的工作流了就回总览。提示（带撤销）在那边弹；用 replace，按返回不会又打开删掉的工作流
  const rest = (await api("GET", "/api/workflows")).some((s) => s.platform === platform && !s.id.startsWith("_draft/"));
  const q = new URLSearchParams({ ...(rest && { app: platform }), deleted: got?.undo ?? "" });
  location.replace(`/apps?${q}`);
  return "";
});
document.addEventListener("cw:command", (e) => { if (e.detail?.id === "action.undo") loadList(); });  // 撤销了删除：列表里回来
