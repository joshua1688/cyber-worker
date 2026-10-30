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
    : `<p class="muted mon-empty">还没读过。${s.paused ? "继续以后" : s.every_seconds ? "过几秒" : s.signal ? "有提示时" : "到点了"}会自动去读，也可以点右上角「现在读一次」。</p>`;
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
  const now = c.every_seconds ? "always" : c.signal ? "signal" : "timer";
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
          <button type="button" data-v="signal" class="${now === "signal" ? "on" : ""}" ${c.signal ? "" : "disabled title=\"还没框提示的位置：在「加一个监控」时框\""}>有提示时</button>
          <button type="button" data-v="timer" class="${now === "timer" ? "on" : ""}">定时</button>
          <button type="button" data-v="always" class="${now === "always" ? "on" : ""}" ${flow?.read_only ? "" : "disabled title=\"只给一直开着的窗口用：这个流程每次要先点开，会动鼠标\""}>一直读</button></div>`,
        "有提示时：截图看提示那一块变没变，变了才去读。一直读：一直开着的窗口只截图，你用着电脑也照读。要先点开的，只在你不用电脑时才去读")}
      ${now === "timer" ? field("每隔", `<input type="number" class="input" data-c="every_minutes" min="5" max="1440" value="${c.every_minutes}"><span class="muted">分钟读一次</span>`) : ""}
      ${now === "always" ? field("每隔", `<input type="number" class="input" data-c="every_seconds" min="10" max="600" value="${c.every_seconds}"><span class="muted">秒读一次</span>`) : ""}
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

async function onDetailClick(e) {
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
    // 「一直读」不去掉提示的位置：换回「有提示时」还能用
    const v = whenBtn.dataset.v;
    if (v === "always" && !M.d.config.every_seconds) await patch({ every_seconds: 15 });
    else if (v === "signal" && M.d.config.every_seconds) await patch({ every_seconds: null });
    else if (v === "timer" && (M.d.config.signal || M.d.config.every_seconds)) await patch({ no_signal: true, every_seconds: null });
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
}
document.addEventListener("click", onDetailClick);

document.addEventListener("change", (e) => {
  const c = e.target.dataset.c;
  if (c === "name" && e.target.value.trim()) patch({ name: e.target.value.trim() });
  else if (c === "flow") patch({ flow: e.target.value });
  else if (c === "every_minutes") patch({ every_minutes: Math.max(5, +e.target.value || 120) });
  else if (c === "every_seconds") patch({ every_seconds: Math.min(600, Math.max(10, +e.target.value || 15)) });
  else if (e.target.dataset.var) {
    const inputs = { ...(M.d.config.inputs || {}), [e.target.dataset.var]: e.target.value };
    patch({ inputs });
  }
});

// 读完一次（后台到点了、或者点了「现在读一次」）：刷新，选中最新那次
connectEvents((ev) => {
  if (Q.has("new")) return onNewEvent(ev);
  if (ev.type === "monitor_run" && ev.key === M.key) {
    M.reading = false;
    M.sel = 0;
    load();
    if (!ev.ok) toast(human(ev.reason) || "没读到", true);
    else toast(ev.new ? `读到 ${ev.new} 条新的` : "读完了，没有新的", "info");
  }
}, () => M.d && load());

// ---------------- 加一个监控（/monitor?new=1&app=qq[&flow=…&name=…]） ----------------
// 按四块积木一步一步来：盯什么 › 怎么到那里 › 读哪里 › 怎么算新的 › 什么时候读。
// 「先点开再读」就在这一页录（不跳到流程编辑器）；「一直开着」选一个开着的窗口，不用录。
// 「用已有的流程」直接跳到「什么时候读」（流程里已经有「读取」了）。

const Q = new URLSearchParams(location.search);
const STEPS = ["盯什么", "怎么到那里", "读哪里", "怎么算新的", "什么时候读"];
const N = { app: Q.get("app"), name: Q.get("name") || "", flow: Q.get("flow"), step: Q.get("flow") ? 4 : 0,
  existing: !!Q.get("flow"), useExisting: false, pickFlow: null, inputs: {}, info: null,
  reach: "open", windows: null, picking: false, flowId: null, detail: null, recording: false, stopping: false, recId: null,
  win: "main", frame: "latest", whole: false, region: null, preview: null,
  newAt: "bottom", readOnly: false, when: "signal", every: 60, seconds: 15, signal: null };

async function loadNew() {
  N.info = await attempt(() => api("GET", `/api/monitors/new?app=${encodeURIComponent(N.app)}${N.flow ? `&flow=${encodeURIComponent(N.flow)}` : ""}`));
  if (!N.info) return;
  if (N.flow) {
    N.signal = N.info.signal?.region || null;
    N.readOnly = !!N.info.flow?.read_only;
    if (!N.signal && N.when === "signal" && !N.info.signal) N.when = "timer";  // 没有画面可以点提示：默认定时
  }
  renderNew();
}

function choice(on, attrs, title, desc, extra = "") {
  return `<button type="button" class="choice ${on ? "on" : ""}" ${attrs}><span class="choice-dot"></span>
    <span class="choice-text"><b>${title}</b><small>${desc}</small>${extra}</span></button>`;
}

// 新内容在哪的小图：青色那条是新的
function bars(at) {
  const b = ["", "", ""];
  at === "bottom" ? b.push("new") : at === "top" ? b.unshift("new") : b.splice(2, 0, "new");
  return `<span class="new-bars" aria-hidden="true">${b.map((c) => `<i class="${c}"></i>`).join("")}</span>`;
}

function progress() {
  return `<ol class="mon-steps">${STEPS.map((s, i) => `<li class="${i === N.step ? "on" : i < N.step ? "done" : ""}">${
    i < N.step ? "✓ " : ""}${s}</li>`).join("")}</ol>`;
}

function renderNew() {
  const back = `/apps?app=${encodeURIComponent(N.app)}&tab=monitors`;
  document.title = "加一个监控 · 赛博打工人";
  $("#mon-bar").innerHTML = `
    <div class="flow-picker">
      <a class="mp-back" href="${back}" title="回到这个应用的监控" aria-label="回到这个应用的监控">${icon("chevron")}</a>
      <span class="mp-trigger mon-title">${avatar(N.app, "", N.info.app_title)}
        <span class="mp-text"><small>${escapeHtml(N.info.app_title)} › 监控</small><b>加一个监控</b></span></span>
    </div>`;
  $("#mon-main").className = "mon-new-page";
  const screen = [whatStep, reachStep, whereStep, newStep, whenStep][N.step]();
  $("#mon-main").innerHTML = `<section class="card mon-new ${N.step === 2 ? "wide" : ""}">${progress()}${screen}</section>`;
  hydrateIcons(document.body);
}

const foot = (...html) => `<div class="mon-new-foot">${html.join("")}</div>`;
const prevBtn = (disabled) => `<button type="button" class="btn" data-act="prev" ${disabled ? "disabled" : ""}>上一步</button>`;

// ① 盯什么
function whatStep() {
  const flows = N.info.flows;
  const pick = flows.find((f) => f.stem === N.pickFlow) || flows[0];
  const vars = N.useExisting && pick ? pick.variables.map((v) => field(`<span class="var-name">{${escapeHtml(v)}}</span>`,
    `<input type="text" class="input" data-nvar="${escapeHtml(v)}" value="${escapeHtml(N.inputs[v] || "")}" placeholder="${escapeHtml(pick.notes?.[v] || "")}">`,
    pick.notes?.[v] || "填进流程的这个变量")).join("") : "";
  const existing = flows.length ? `<label class="mon-existing"><input type="checkbox" id="n-existing" ${N.useExisting ? "checked" : ""}>
      用已有的流程去读<small class="muted">一个流程可以给好几个监控用：比如「读群消息」，每个监控填自己的群名</small></label>
    ${N.useExisting ? `<div class="fields">${field("流程", `<select class="input" id="n-flow">${flows.map((f) =>
      `<option value="${escapeHtml(f.stem)}" ${f === pick ? "selected" : ""}>${escapeHtml(f.name)}</option>`).join("")}</select>`)}${vars}</div>` : ""}` : "";
  return `<h2>盯什么</h2>
    <label for="n-name">随便起个名字</label>
    <input id="n-name" class="input" value="${escapeHtml(N.name)}" placeholder="比如：周末徒步群 · 新消息">
    ${existing}
    ${foot(`<button type="button" class="btn primary" data-act="next">${N.useExisting ? "下一步：什么时候读 →" : "下一步 →"}</button>`)}`;
}

// ② 怎么到那里：先点开再读（就在这一页录）/ 一直开着，直接读（选一个开着的窗口）
function reachStep() {
  const app = N.info.app_title;
  const hk = prettyKey(N.recHotkey);
  let open = "";
  if (N.reach === "open") {
    open = N.recording ? `<div class="mon-rec">
        <div class="mon-rec-head"><span class="rec-dot live"></span><b>${N.stopping ? "正在保存录制…" : `正在录 ${escapeHtml(app)}`}</b>
          <button type="button" class="btn sm" data-act="stop-rec" ${N.stopping ? "disabled" : ""}>■ 停止${hk ? ` <kbd>${escapeHtml(hk)}</kbd>` : ""}</button></div>
        <ol class="mon-rec-steps">
          <li class="${N.stopping ? "done" : "on"}">在 ${escapeHtml(app)} 里点开要盯的地方（比如那个群）</li>
          <li class="${N.stopping ? "on" : ""}">点开了？${hk ? `按 <kbd>${escapeHtml(hk)}</kbd> 停下，不用切回来` : "回来点「停止」"}</li>
          <li>回来框出要读的那块</li></ol></div>`
      : `<div class="mon-rec-start">
        <button type="button" class="btn primary" data-act="record" ${N.picking ? "disabled" : ""}><span class="rec-dot"></span>${
          N.picking ? "去点一下那个窗口…" : N.flowId ? "重新录" : "开始录"}</button>
        <small class="muted">${N.info.window ? `马上开始录 ${escapeHtml(app)} 的窗口：你去点开要盯的地方，${hk ? `按 ${escapeHtml(hk)}` : "回来点「停止」"}停下`
          : "先点一下那个窗口，然后去点开要盯的地方"}</small></div>`;
  }
  let always = "";
  if (N.reach === "always") {
    const own = (N.windows || []).filter((w) => !N.info.window || w.app === N.info.window.app);
    const list = N.windows === null ? `<p class="muted">正在列出开着的窗口…</p>`
      : own.length ? `<div class="mon-wins">${own.map((w, i) => `<button type="button" class="mon-win" data-win="${N.windows.indexOf(w)}">
          <b>${escapeHtml(w.title || w.app)}</b><small class="muted">${escapeHtml(w.app)} · ${w.width}×${w.height}${w.minimized ? " · 最小化了" : ""}</small></button>`).join("")}</div>`
      : `<p class="muted">${escapeHtml(app)} 现在没有开着的窗口：先把要盯的那个窗口打开</p>`;
    always = `${list}<small class="muted">都不是？<button type="button" class="link" data-act="pick-win" ${N.picking ? "disabled" : ""}>${
      N.picking ? "去点一下那个窗口…" : "去点一下那个窗口"}</button></small>`;
  }
  return `<h2>怎么到那里</h2>
    <p class="muted">每次读之前，要做什么才看得到它？</p>
    ${choice(N.reach === "open", `data-reach="open" ${N.recording ? "disabled" : ""}`, "先点开再读",
      "要盯的地方平时看不到：藏在会话列表里的群、朋友圈、评论区。录一下怎么点开，每次读前它自己点开（会动鼠标，等你停手才去）")}
    ${open ? `<div class="choice-more">${open}</div>` : ""}
    ${choice(N.reach === "always", `data-reach="always" ${N.recording ? "disabled" : ""}`, "一直开着，直接读",
      "要盯的窗口一直开在屏幕上：挂着的聊天窗口、直播弹幕、网页后台。只截图不动鼠标，你用着电脑也能读；窗口关了就读不到")}
    ${always ? `<div class="choice-more">${always}</div>` : ""}
    ${foot(prevBtn(N.recording))}`;
}

// ③ 读哪里：在画面上框一块（默认中间大块），或者整个窗口；右边马上试读
function winSize() {
  const f = N.detail.flow;
  return N.win === "main" ? f.window : f.windows?.[N.win] || f.window;
}

function frameUrl() {
  const fr = N.detail.frames;
  return fr[N.frame]?.[N.win]?.url || fr.reference?.[N.win]?.url || fr.latest?.[N.win]?.url || null;
}

function whereStep() {
  const s = winSize(), r = N.region, url = frameUrl();
  const box = r ? `left:${(r.x / s.width) * 100}%;top:${(r.y / s.height) * 100}%;width:${(r.w / s.width) * 100}%;height:${(r.h / s.height) * 100}%` : "";
  const shot = url ? `<div class="signal-shot read-shot ${N.whole ? "whole" : ""}" id="read-shot"><img src="${url}" alt="要读的画面" draggable="false">
      ${r ? `<div class="read-box" style="${box}"></div>` : ""}</div>` : `<p class="muted">没有这个窗口的画面</p>`;
  const blocks = N.preview === null ? `<p class="muted">正在试读…</p>`
    : N.preview.error ? `<p class="bad-text">${escapeHtml(N.preview.error)}</p>`
    : N.preview.length ? `<ol class="read-blocks">${N.preview.map((b) => `<li class="${b.kind}">${escapeHtml(b.kind === "image" ? "[图片]" : b.text)}</li>`).join("")}</ol>`
    : `<p class="muted">这块里没读到字：换一块试试</p>`;
  return `<h2>读哪里</h2>
    <div class="seg mon-where" role="group">
      <button type="button" data-whole="0" class="${N.whole ? "" : "on"}">框一块</button>
      <button type="button" data-whole="1" class="${N.whole ? "on" : ""}">整个窗口</button></div>
    <div class="mon-read">
      <div>${shot}<small class="muted">${N.whole ? "读整个窗口" : "已经框了中间那一大块：不对就在图上拖一块（比如只框聊天记录，别框标题栏和输入框）"}</small></div>
      <div class="mon-read-try"><b>试读${Array.isArray(N.preview) ? `到 ${N.preview.length} 段` : ""}</b>${blocks}</div>
    </div>
    ${foot(prevBtn(), `<button type="button" class="btn primary" data-act="next" ${r ? "" : "disabled"}>下一步 →</button>`)}`;
}

// ④ 怎么算新的
function newStep() {
  return `<h2>怎么算新的</h2>
    <p class="muted">和上次读到的比，新冒出来的在哪？</p>
    ${choice(N.newAt === "bottom", 'data-new="bottom"', "新的在下面", "聊天记录", bars("bottom"))}
    ${choice(N.newAt === "top", 'data-new="top"', "新的在上面", "朋友圈、动态、按时间排的评论", bars("top"))}
    ${choice(N.newAt === "any", 'data-new="any"', "没见过的就算", "按热度排的评论：新的可能插在中间，只看以前见没见过", bars("any"))}
    <p class="muted mon-new-note">「3 分钟前」「昨天 21:30」这类会自己变的时间，比的时候不算。选错了：读到的「新内容」会是旧的那几条</p>
    ${foot(prevBtn(), `<button type="button" class="btn primary" data-act="next">下一步 →</button>`)}`;
}

// ⑤ 什么时候读
function whenStep() {
  const sig = N.info.signal;
  const r = N.signal;
  const box = sig && r ? `left:${(r.x / sig.width) * 100}%;top:${(r.y / sig.height) * 100}%;width:${(r.w / sig.width) * 100}%;height:${(r.h / sig.height) * 100}%` : "";
  const shot = sig ? `<div class="signal-shot" id="signal-shot"><img src="${sig.url}" alt="画面" draggable="false">
      ${r ? `<div class="signal-box" style="${box}"></div>` : ""}</div>
      <small class="muted">${r ? "盯着框里这一块：变了就去读。不对就在图上点一下那个提示，或者拖一块" : "在图上点一下会冒出提示的地方（红点、未读数、「新消息」），或者拖一块"}</small>` : "";
  const from = N.existing ? `<p class="muted">「${escapeHtml(N.name || N.info.flow?.name || "")}」用流程「${escapeHtml(N.info.flow?.name || N.flow)}」去读</p>` : "";
  return `<h2>什么时候读</h2>${from}
    ${choice(N.when === "signal", `data-when="signal" ${sig ? "" : "disabled"}`, "有提示时",
      sig ? "只截图看那个提示变没变，变了才去读，不动鼠标" : "没有画面可以点提示：用定时", N.when === "signal" ? shot : "")}
    ${choice(N.when === "timer", 'data-when="timer"', "定时", `每 <input type="number" class="input every" id="n-every" min="5" max="1440" value="${N.every}"> 分钟读一次`)}
    ${choice(N.when === "always", `data-when="always" ${N.readOnly ? "" : "disabled"}`, "一直读",
      N.readOnly ? `每 <input type="number" class="input every" id="n-seconds" min="10" max="600" value="${N.seconds}"> 秒读一次：一直开着的窗口只截图，你用着电脑也照读`
        : "只给「一直开着，直接读」的窗口用：每次要先点开的，会动鼠标，不能读得这么勤")}
    <p class="muted mon-new-note">第一次只把现在的内容记下来，之后新冒出来的才算新的。</p>
    ${foot(prevBtn(), `<button type="button" class="btn primary" data-act="create" ${N.when === "signal" && !r ? "disabled" : ""}>${icon("plus")}完成，开始盯着</button>`)}`;
}

// ---- 每一步的动作 ----

async function newFlow(w) {
  // 读的流程建在这个应用里：名字跟着监控走，以后在「流程」页也找得到
  const d = await attempt(() => api("POST", "/api/flows", { name: `读「${N.name}」`, app: w.app, title: w.match_title,
    width: w.width, height: w.height, platform: N.app }));
  const saved = d && await attempt(() => api("POST", `/api/flows/${d.id}/commit`));
  if (!saved) return false;
  N.flowId = saved.id;
  N.detail = saved;
  return true;
}

async function pickWindow() {
  N.picking = true;
  renderNew();
  try {
    return await attempt(() => api("POST", "/api/windows/pick"));
  } finally {
    N.picking = false;
  }
}

async function startRecording() {
  if (!N.flowId) {
    const w = N.info.window ? { ...N.info.window } : await pickWindow();
    if (!w || !(await newFlow(w))) return renderNew();
  }
  // 快捷键停止录制用的是「当前流程」：告诉服务端是这个
  await attempt(() => api("POST", "/api/current", { flow_id: N.flowId }));
  if (!(await attempt(() => api("POST", "/api/record/start", { flow_id: N.flowId, record_append: false })))) return renderNew();
  N.recording = true;
  N.stopping = false;
  renderNew();
}

// 录完（点了停止，或者按了快捷键）：切到「读哪里」，画面用录完那一刻的样子（刚点开群）
function recordDone(r) {
  if (r.id !== N.flowId || r.rec_id === N.recId) return;
  N.recId = r.rec_id;
  N.recording = N.stopping = false;
  N.detail = r;
  const last = [...r.flow.steps].reverse().find((s) => s.action !== "wait");
  N.win = r.last_win || last?.win || "main";
  N.frame = r.frames.latest?.[N.win] ? "latest" : "reference";
  if (!r.added) toast(`没录到操作：读的时候就直接读窗口现在的样子。要先点开，就回到上一步「重新录」`, "info");
  goWhere();
}

function goWhere() {
  N.step = 2;
  N.whole = false;
  const s = winSize();
  N.region = { x: 0, y: Math.round(s.height * 0.12), w: s.width, h: Math.round(s.height * 0.7) };
  renderNew();
  tryRead();
}

let readSeq = 0;
async function tryRead() {
  const seq = ++readSeq;
  N.preview = null;
  renderNew();
  try {
    const d = await api("POST", `/api/flows/${N.flowId}/read-preview`, { ...N.region, frame: N.frame, win: N.win === "main" ? null : N.win });
    if (seq === readSeq) N.preview = d.blocks;
  } catch (e) {
    if (seq === readSeq) N.preview = { error: e.message };
  }
  if (seq === readSeq && N.step === 2) renderNew();
}

async function saveRead() {
  const d = await attempt(() => api("POST", "/api/monitors/read-step", { flow_id: N.flowId, ...N.region, new_at: N.newAt, win: N.win }));
  if (!d) return;
  N.flow = d.stem;
  N.readOnly = d.read_only;
  N.when = "signal";
  N.step = 4;
  history.replaceState(null, "", `/monitor?new=1&app=${encodeURIComponent(N.app)}&name=${encodeURIComponent(N.name)}`);
  loadNew();
}

async function createMonitor() {
  const d = await attempt(() => api("POST", "/api/monitors", { app: N.app, name: N.name || N.info.flow?.name || "新监控",
    flow: N.flow, inputs: N.inputs, signal: N.when === "signal" ? N.signal : null, every_minutes: N.every,
    every_seconds: N.when === "always" ? N.seconds : null }));
  if (d) location.href = `/monitor?key=${encodeURIComponent(d.key)}`;
}

// 按快捷键停止：页面没发请求，靠推送知道在保存、录完了
function onNewEvent(ev) {
  if (!N.recording || ev.flow_id && ev.flow_id !== N.flowId) return;
  if (ev.type === "record_state" && ev.stopping) {
    N.stopping = true;
    renderNew();
  } else if (ev.type === "record_done") recordDone(ev);
}

async function onNewClick(e) {
  if (e.target.closest("input, #signal-shot, #read-shot")) return;
  const reach = e.target.closest("[data-reach]");
  if (reach && !reach.disabled) {
    N.reach = reach.dataset.reach;
    if (N.reach === "always" && N.windows === null) {
      renderNew();
      N.windows = (await attempt(() => api("GET", "/api/windows"))) || [];
    }
    return renderNew();
  }
  const win = e.target.closest("[data-win]");
  if (win) {
    if (await newFlow(N.windows[+win.dataset.win])) {
      N.win = "main";
      N.frame = "reference";
      goWhere();
    }
    return;
  }
  const whole = e.target.closest("[data-whole]");
  if (whole) {
    N.whole = whole.dataset.whole === "1";
    const s = winSize();
    N.region = N.whole ? { x: 0, y: 0, w: s.width, h: s.height } : { x: 0, y: Math.round(s.height * 0.12), w: s.width, h: Math.round(s.height * 0.7) };
    return tryRead();
  }
  const nw = e.target.closest("[data-new]");
  if (nw) {
    N.newAt = nw.dataset.new;
    return renderNew();
  }
  const w = e.target.closest("[data-when]");
  if (w && !w.disabled) {
    N.when = w.dataset.when;
    return renderNew();
  }
  const act = e.target.closest("[data-act]");
  if (!act || act.disabled) return;
  switch (act.dataset.act) {
    case "next":
      if (N.step === 0) {
        N.name = $("#n-name").value.trim();
        if (!N.name) return toast("先起个名字，比如「周末徒步群 · 新消息」", true);
        if (N.useExisting) {
          N.flow = $("#n-flow").value;
          N.existing = true;
          N.step = 4;
          history.replaceState(null, "", `/monitor?new=1&app=${encodeURIComponent(N.app)}&flow=${encodeURIComponent(N.flow)}&name=${encodeURIComponent(N.name)}`);
          return loadNew();
        }
        N.step = 1;
      } else if (N.step === 2) N.step = 3;
      else if (N.step === 3) return saveRead();
      return renderNew();
    case "prev":
      N.step = N.existing && N.step === 4 ? 0 : N.step === 4 ? 3 : N.step - 1;
      if (N.step === 0) N.existing = false;
      return renderNew();
    case "record":
      return startRecording();
    case "stop-rec":
      N.stopping = true;
      renderNew();
      const r = await attempt(() => api("POST", "/api/record/stop"));
      if (r) recordDone(r);
      return;
    case "pick-win": {
      const picked = await pickWindow();
      if (picked && (await newFlow(picked))) {
        N.win = "main";
        N.frame = "reference";
        return goWhere();
      }
      return renderNew();
    }
    case "create":
      return createMonitor();
  }
}

// 在画面上拖一块（换算成窗口里的点）；只点一下：读取区域不算，信号区域就在点的地方放一小块（点一下那个提示）
function dragBox(e, el, size, set, onDone, tap) {
  e.preventDefault();
  const rect = el.getBoundingClientRect();
  const pt = (ev) => ({ x: Math.max(0, Math.min(size.width, ((ev.clientX - rect.left) / rect.width) * size.width)),
    y: Math.max(0, Math.min(size.height, ((ev.clientY - rect.top) / rect.height) * size.height)) });
  const a = pt(e);
  let r = null;
  const move = (ev) => {
    const p = pt(ev);
    r = { x: Math.round(Math.min(a.x, p.x)), y: Math.round(Math.min(a.y, p.y)), w: Math.round(Math.abs(p.x - a.x)), h: Math.round(Math.abs(p.y - a.y)) };
    const box = el.querySelector(".signal-box, .read-box");
    if (box) Object.assign(box.style, { left: `${(r.x / size.width) * 100}%`, top: `${(r.y / size.height) * 100}%`,
      width: `${(r.w / size.width) * 100}%`, height: `${(r.h / size.height) * 100}%` });
  };
  const up = () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    if (r && r.w >= 8 && r.h >= 8) set(r);
    else if (tap) set(tap(a));
    onDone();
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

const TAP_W = 96, TAP_H = 44;  // 点一下提示：围着点的地方的一小块（红点、未读数、一行字的右半边都盖得住）

if (Q.has("new")) {
  document.removeEventListener("click", onDetailClick);
  document.addEventListener("click", onNewClick);
  document.addEventListener("change", (e) => {
    if (e.target.id === "n-existing") {
      N.useExisting = e.target.checked;
      N.name = $("#n-name").value;
      renderNew();
    } else if (e.target.id === "n-flow") {
      N.pickFlow = e.target.value;
      N.inputs = {};
      N.name = $("#n-name").value;
      renderNew();
    } else if (e.target.dataset.nvar) N.inputs[e.target.dataset.nvar] = e.target.value;
    else if (e.target.id === "n-every") N.every = Math.max(5, +e.target.value || 60);
    else if (e.target.id === "n-seconds") N.seconds = Math.min(600, Math.max(10, +e.target.value || 15));
    else if (e.target.id === "n-name") N.name = e.target.value;
  });
  document.addEventListener("mousedown", (e) => {
    const sig = e.target.closest("#signal-shot");
    if (sig && N.info?.signal) {
      const s = N.info.signal;
      return dragBox(e, sig, s, (r) => { N.signal = r; }, renderNew, (p) => ({
        x: Math.round(Math.max(0, Math.min(s.width - TAP_W, p.x - TAP_W / 2))), y: Math.round(Math.max(0, Math.min(s.height - TAP_H, p.y - TAP_H / 2))),
        w: Math.min(TAP_W, s.width), h: Math.min(TAP_H, s.height) }));
    }
    const rd = e.target.closest("#read-shot");
    if (rd && !N.whole) dragBox(e, rd, winSize(), (r) => { N.region = r; }, tryRead);
  });
  api("GET", "/api/status").then((st) => { N.recHotkey = st.record_hotkey; }).catch(() => {});
  loadNew();
} else if (M.key) load();
else location.href = "/apps";
