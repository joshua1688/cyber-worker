// 监控详情：和流程编辑器同一套三栏。左：每次读取；中：那一次读到的画面；右：「这一次」读到了什么、怎么知道是新的 /「设置」。
// 上面：回到应用的监控页、暂停 / 继续、现在读一次。读完一次服务端推 monitor_run，这页自己刷新
"use strict";

const M = { key: new URLSearchParams(location.search).get("key"), d: null, sel: 0, tab: "run", reading: false };
const [APP, MID] = (M.key || "/").split("/");
const api_ = (path = "") => `/api/monitors/${encodeURIComponent(APP)}/${encodeURIComponent(MID)}${path}`;

async function load() {
  try {
    M.d = await api("GET", api_());
  } catch (e) {
    $("#mon-main").innerHTML = `<div class="empty" style="grid-column:1/-1"><h3>${escapeHtml(e.message)}</h3>
      <p><a href="/apps${APP ? `?app=${encodeURIComponent(APP)}&tab=monitors` : ""}">回到应用页</a></p></div>`;
    return;
  }
  M.sel = Math.min(M.sel, Math.max(0, M.d.runs.length - 1));
  render();
}

// 说明收进 ⓘ（鼠标停上去看），不占地方（同 editor.js 的 field）
function field(label, html, help) {
  const hint = help ? ` <span class="hint" title="${escapeHtml(help)}" aria-label="${escapeHtml(help)}" role="img">${icon("info")}</span>` : "";
  return `<label>${label}${hint}</label><div class="row">${html}</div>`;
}

function when(at) {
  const today = new Date().toLocaleDateString("sv-SE");
  return at.slice(0, 10) === today ? at.slice(11, 16) : `${at.slice(5, 10)} ${at.slice(11, 16)}`;
}

// 一次读取在左栏怎么写
function runLine(r) {
  if (!r.ok) return `<span class="bad-text">没读到</span>`;
  if (r.first) return `<span class="muted">第一次：记下现在的内容</span>`;
  return r.new.length ? `<span class="ok-text">新 ${r.new.length} 条</span>` : `<span class="muted">没有新的</span>`;
}

// 「怎么知道是新的」：一句人话
function whyNew(r) {
  if (!r.ok) return advise({ status: "failed", detail: r.reason })?.text || r.reason;
  if (r.first) return "第一次读（或者刚从暂停恢复）：只把现在看得到的记下来，不算新的。之后再读，接在它后面的才是新的。";
  if (r.gap) return "和上次读到的一段都对不上：多半是新的太多，一屏装不下了，看得见的都当成新的，前面可能还有没读到的。";
  if (!r.new.length) return `和上次一样，读到「${r.matched}」为止，后面没有新的。`;
  return `上次读到「${r.matched}」为止，这次在同一个位置对上了，后面 ${r.new.length} 条就是新的。`;
}

function render() {
  const d = M.d, s = d.summary;
  document.title = `${s.name} · 监控 · 赛博打工人`;
  const back = `/apps?app=${encodeURIComponent(APP)}&tab=monitors`;
  $("#mon-bar").innerHTML = `
    <div class="flow-picker">
      <a class="mp-back" href="${back}" title="回到这个应用的监控" aria-label="回到这个应用的监控">${icon("chevron")}</a>
      <a class="mp-trigger mon-title" href="${back}">
        ${avatar(APP, "", d.app_title)}
        <span class="mp-text"><small>${escapeHtml(d.app_title)} › 监控</small><b>${escapeHtml(s.name)}</b></span>
      </a>
      <span class="run-state ${s.status === "error" ? "bad" : s.status === "paused" ? "none" : "ok"}">${
        s.status === "paused" ? "暂停" : s.status === "error" ? "● 上次没读到" : "● 在看"}</span>
    </div>
    <div class="mon-actions">
      <button type="button" class="btn" data-act="pause">${s.paused ? `${icon("play")}继续` : `${icon("stop")}暂停`}</button>
      <button type="button" class="btn primary" data-act="read" ${M.reading ? "disabled" : ""}>${icon("eye")}${
        M.reading ? "排队中，等你不用电脑时读…" : "现在读一次"}</button>
    </div>`;

  const runs = d.runs;
  const r = runs[M.sel];
  const list = runs.length ? `<ol class="mon-runs">${runs.map((x, i) => `
      <li><button type="button" data-run="${i}" class="${i === M.sel ? "on" : ""}"><b>${when(x.at)}</b>${runLine(x)}</button></li>`).join("")}</ol>`
    : `<p class="muted mon-empty">还没读过。${s.paused ? "继续以后" : s.signal ? "有未读时" : "到点了"}会自动去读，也可以点右上角「现在读一次」。</p>`;
  const shot = r?.screenshot ? `<img src="${r.screenshot}" alt="${when(r.at)} 读到的画面">`
    : `<p class="muted">${r ? "这一次没有截图（没读成，或者截图已经过了保留期）" : "读过以后，这里是那一次读到的画面"}</p>`;
  $("#mon-main").innerHTML = `
    <section class="card">
      <div class="card-head"><b>读取记录</b><span class="muted">${runs.length ? `最近 ${runs.length} 次` : ""}</span></div>
      ${list}
    </section>
    <section class="card mon-shot">
      <div class="card-head"><b>${r ? `${when(r.at)} 读到的画面` : "读到的画面"}</b>${r?.run_id ? `<a class="muted" href="/audit?run=${encodeURIComponent(r.run_id)}">在审计里看 ›</a>` : ""}</div>
      <div class="mon-shot-body">${shot}</div>
    </section>
    <section class="card" id="mon-panel">
      <div class="tabs" role="tablist">
        <button type="button" data-tab="run" class="${M.tab === "run" ? "on" : ""}">这一次</button>
        <button type="button" data-tab="settings" class="${M.tab === "settings" ? "on" : ""}">设置</button>
      </div>
      <div class="mon-pane">${M.tab === "run" ? runPane(r) : settingsPane()}</div>
    </section>`;
  hydrateIcons(document.body);
}

function runPane(r) {
  if (!r) return `<p class="muted">还没读过。</p>`;
  const items = r.new.map((p) => `<li class="${p.kind}">${escapeHtml(p.text)}</li>`).join("");
  return `
    ${r.ok && !r.first ? `<div class="mon-sub">${r.new.length ? `新的 ${r.new.length} 条` : "没有新的"}</div>
      ${items ? `<ol class="read-blocks mon-new">${items}</ol>` : ""}` : ""}
    <div class="mon-sub">${r.ok ? "怎么知道是新的" : "为什么没读到"}</div>
    <p class="${r.ok ? "" : "bad-text"} mon-why">${escapeHtml(whyNew(r))}</p>`;
}

function settingsPane() {
  const d = M.d, c = d.config;
  const flow = d.flows.find((f) => f.stem === c.flow);
  const vars = flow ? flow.variables : Object.keys(c.inputs || {});
  const choices = flow ? d.flows : [{ stem: c.flow, name: c.flow + "（已经不在了）" }, ...d.flows];
  const options = choices.map((f) =>
    `<option value="${escapeHtml(f.stem)}" ${f.stem === c.flow ? "selected" : ""}>${escapeHtml(f.name)}</option>`).join("");
  return `
    <div class="fields">
      ${field("名字", `<input type="text" class="input" data-c="name" value="${escapeHtml(c.name)}">`)}
      ${field("怎么读", `<select class="input" data-c="flow">${options}</select>
        ${flow ? `<a class="link" href="/?flow=${encodeURIComponent(flow.id)}">打开 ›</a>` : ""}`,
        "用哪个流程去读：只列出带「读取」步骤、不会发送的流程")}
      ${vars.map((v) => field(`<span class="var-name">{${escapeHtml(v)}}</span>`,
        `<input type="text" class="input" data-var="${escapeHtml(v)}" value="${escapeHtml(c.inputs?.[v] || "")}" placeholder="${escapeHtml(flow?.notes?.[v] || "")}">`,
        flow?.notes?.[v] || "填进流程的这个变量")).join("")}
      ${field("什么时候", `<div class="seg" data-c="when">
          <button type="button" data-v="signal" class="${c.signal ? "on" : ""}" ${c.signal ? "" : "disabled title=\"还没框信号区域：在「加一个监控」时框\""}>有未读时</button>
          <button type="button" data-v="timer" class="${c.signal ? "" : "on"}">定时</button></div>`,
        "有未读时：截图看信号那一块变没变，变了才去读，不动鼠标。都只在你不用电脑时才真的去读")}
      ${c.signal ? "" : field("每隔", `<input type="number" class="input" data-c="every_minutes" min="5" max="1440" value="${c.every_minutes}"><span class="muted">分钟读一次</span>`)}
    </div>
    <div class="danger-zone">
      <span><b>删除这个监控</b><small>它的读取记录一起删；流程不动</small></span>
      <button type="button" class="btn danger-ghost sm" data-act="delete">${icon("trash")}删除</button>
    </div>`;
}

// ---------------- 交互 ----------------

async function patch(body) {
  const d = await attempt(() => api("PATCH", api_(), body));
  if (d) {
    M.d = d;
    render();
  }
}

document.addEventListener("click", async (e) => {
  const run = e.target.closest("[data-run]");
  if (run) {
    M.sel = +run.dataset.run;
    render();
    return;
  }
  const tab = e.target.closest("[data-tab]");
  if (tab) {
    M.tab = tab.dataset.tab;
    render();
    return;
  }
  const whenBtn = e.target.closest('[data-c="when"] button');
  if (whenBtn && !whenBtn.disabled) {
    if (whenBtn.dataset.v === "timer" && M.d.config.signal) await patch({ no_signal: true });
    return;
  }
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "pause") {
    const d = await attempt(() => api("POST", api_("/pause"), { paused: !M.d.summary.paused }));
    if (d) {
      M.d = d;
      render();
      toast(d.summary.paused ? "暂停了：先不读这个" : "继续盯着：这次只记下现在的内容，暂停期间的不算新的", "info");
    }
  } else if (act === "read") {
    if (await attempt(() => api("POST", api_("/read")))) {
      M.reading = true;
      render();
    }
  } else if (act === "delete") {
    confirmClick(e.target.closest("[data-act]"), "再点一次删除", async () => {
      if (await attempt(() => api("DELETE", api_()))) location.href = `/apps?app=${encodeURIComponent(APP)}&tab=monitors`;
    });
  }
});

document.addEventListener("change", (e) => {
  const c = e.target.dataset.c;
  if (c === "name" && e.target.value.trim()) patch({ name: e.target.value.trim() });
  else if (c === "flow") patch({ flow: e.target.value });
  else if (c === "every_minutes") patch({ every_minutes: Math.max(5, +e.target.value || 120) });
  else if (e.target.dataset.var) {
    const inputs = { ...(M.d.config.inputs || {}), [e.target.dataset.var]: e.target.value };
    patch({ inputs });
  }
});

// 读完一次（后台到点了、或者点了「现在读一次」）：刷新，选中最新那次
connectEvents((ev) => {
  if (ev.type === "monitor_run" && ev.key === M.key) {
    M.reading = false;
    M.sel = 0;
    load();
    if (!ev.ok) toast(human(ev.reason) || "没读到", true);
    else toast(ev.new ? `读到 ${ev.new} 条新的` : "读完了，没有新的", "info");
  }
}, () => M.d && load());

if (M.key) load();
else location.href = "/apps";
