// 监控详情：和流程编辑器同一套三栏。左：监控记录（每次检查）；中：那一次看到的画面；右：「检查结果」发现了什么、怎么知道是新的 /「监控设置」。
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
  M.stateAt = Date.now();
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
  if (!r.ok) return `<span class="bad-text">没检查成</span>`;
  if (r.first) return `<span class="muted">第一次：记下现在的内容</span>`;
  return r.new.length ? `<span class="ok-text">新 ${r.new.length} 条</span>` : `<span class="muted">没有新的</span>`;
}

// 「怎么知道是新的」：一句人话
function whyNew(r) {
  if (!r.ok) return advise({ status: "failed", detail: r.reason })?.text || r.reason;
  if (r.first) return "第一次检查（或者刚从暂停恢复）：只把现在看得到的记下来，不算新的。之后再检查，接在它后面的才是新的。";
  if (r.gap) return "和上次看到的一段都对不上：多半是新的太多，一屏装不下了，看得见的都当成新的，前面可能还有没看到的。";
  if (M.d.flows.find((f) => f.stem === M.d.config.flow)?.new_at === "any") {
    return r.new.length ? `这一块的内容位置不固定（比如按热度排的评论）：只看以前见没见过，这 ${r.new.length} 条以前没见过，就是新的。`
      : "这一块的内容位置不固定：只看以前见没见过。这次看到的以前都见过，没有新的。";
  }
  if (!r.matched) return "这次什么都没看到（窗口可能还没画出来）：不算新的，上次看到哪还记着。";
  if (!r.new.length) return `和上次一样，看到「${r.matched}」为止，后面没有新的。`;
  return `上次看到「${r.matched}」为止，这次在同一个位置对上了，后面 ${r.new.length} 条就是新的。`;
}

// 在等什么（服务端推 monitor_state）：要动鼠标的读取要等你停手，页面上一直说清楚，能取消
function secs(n) {
  return n >= 60 ? `${Math.floor(n / 60)} 分${n % 60 ? ` ${n % 60} 秒` : "钟"}` : `${n} 秒`;
}
function waitLeft(st) {
  return Math.max(0, st.wait - Math.floor((Date.now() - (M.stateAt || Date.now())) / 1000));
}
function waitText(st) {
  if (st.reading) return "正在检查…";
  if (st.queued) return st.mine ? "马上去检查…" : "排队中：前面有别的监控在检查";
  const left = waitLeft(st);
  return st.mine ? `等你停手 ${secs(Math.max(1, left))}就检查` : `等你停手${left ? ` ${secs(left)}` : ""}再检查（会动鼠标）`;
}

function renderBar() {
  const d = M.d, s = d.summary, st = s.state;
  const back = `/apps?app=${encodeURIComponent(APP)}&tab=monitors`;
  // 和流程编辑器同一套：左边名字框（下面一行小字是状态，像「已自动保存」），右边 44px 的按钮条
  const sub = st ? waitText(st) : s.paused ? "暂停中" : s.status === "error" ? "上次没检查成"
    : s.last ? `在监控 · ${when(s.last.at)} 检查过` : "在监控";
  const tone = st ? "warn" : s.status === "error" ? "bad" : s.paused ? "" : "ok";
  $("#mon-bar").innerHTML = `
    <div class="flow-picker">
      <a class="mp-back" href="${back}" title="回到这个应用的监控" aria-label="回到这个应用的监控">${icon("chevron")}</a>
      <a class="mp-trigger mon-title" href="${back}">
        ${avatar(APP, "", d.app_title)}
        <span class="mp-text"><b><span class="mp-app">${escapeHtml(d.app_title)}</span><span class="mp-sep">›</span>${escapeHtml(s.name)}</b>
          <small class="mon-sub-state ${tone}" title="${sub}">${sub}</small></span>
      </a>
    </div>
    <div class="run-bar" id="run-bar">
      ${st && !st.reading ? `<button type="button" class="btn" data-act="cancel">${icon("x")}取消这次</button>` : ""}
      <button type="button" class="btn" data-act="pause">${s.paused ? `${icon("play")}继续` : `${icon("stop")}暂停`}</button>
      <button type="button" class="btn primary" data-act="read" ${st && (st.mine || !st.wait) ? "disabled" : ""}>${
        icon("eye")}现在检查一次</button>
    </div>`;
  // 顶栏的状态：和编辑器一样，空闲 / 在忙
  const pill = $("#status");
  if (pill) {
    pill.className = "status-pill" + (st ? " busy" : "");
    pill.textContent = st ? (st.reading ? "正在检查" : "等你停手") : "空闲";
  }
}

function render() {
  const d = M.d, s = d.summary;
  document.title = `${s.name} · 监控 · 赛博打工人`;
  renderBar();

  const runs = d.runs;
  const r = runs[M.sel];
  const list = runs.length ? `<ol class="mon-runs">${runs.map((x, i) => `
      <li><button type="button" data-run="${i}" class="${i === M.sel ? "on" : ""}"><b>${when(x.at)}</b>${runLine(x)}</button></li>`).join("")}</ol>`
    : `<p class="muted mon-empty">还没检查过。${s.paused ? "继续以后" : s.every_seconds ? "过几秒" : s.signal ? "有提示时" : "到点了"}会自动去检查，也可以点右上角「现在检查一次」。</p>`;
  const shot = r?.screenshot ? `<img src="${r.screenshot}" alt="${when(r.at)} 看到的画面">`
    : `<p class="muted">${r ? "这一次没有截图（没检查成，或者截图已经过了保留期）" : "检查过以后，这里是那一次看到的画面"}</p>`;
  $("#mon-main").innerHTML = `
    <section class="card">
      <div class="card-head"><b>监控记录</b><span class="muted">${runs.length ? `最近 ${runs.length} 次` : ""}</span></div>
      ${list}
    </section>
    <section class="card mon-shot">
      <div class="card-head"><b>${r ? `${when(r.at)} 看到的画面` : "看到的画面"}</b></div>
      <div class="mon-shot-body">${shot}</div>
    </section>
    <section class="card" id="mon-panel">
      <div class="tabs" role="tablist">
        <button type="button" data-tab="run" class="${M.tab === "run" ? "on" : ""}">${icon("eye")}检查结果</button>
        <button type="button" data-tab="settings" class="${M.tab === "settings" ? "on" : ""}">${icon("sliders")}监控设置</button>
      </div>
      <div class="mon-pane">${M.tab === "run" ? runPane(r) : settingsPane()}</div>
    </section>`;
  hydrateIcons(document.body);
}

function runPane(r) {
  if (!r) return `<p class="muted">还没检查过。</p>`;
  const items = r.new.map((p) => `<li class="${p.kind}">${escapeHtml(p.text)}</li>`).join("");
  return `
    ${r.ok && !r.first ? `<div class="mon-sub">${r.new.length ? `新的 ${r.new.length} 条` : "没有新的"}</div>
      ${items ? `<ol class="read-blocks mon-found">${items}</ol>` : ""}` : ""}
    <div class="mon-sub">${r.ok ? "怎么知道是新的" : "为什么没检查成"}</div>
    <p class="${r.ok ? "" : "bad-text"} mon-why">${escapeHtml(whyNew(r))}</p>
    ${!r.ok && r.run_id ? `<a class="link" href="/audit?run=${encodeURIComponent(r.run_id)}">看详细过程 ›</a>` : ""}`;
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
      ${field("用哪个流程", `<select class="input" data-c="flow">${options}</select>
        ${flow ? `<a class="link" href="/?flow=${encodeURIComponent(flow.id)}">打开 ›</a>` : ""}`,
        "只列出带「读取」步骤、不会发送的流程")}
      ${vars.map((v) => field(`<span class="var-name">{${escapeHtml(v)}}</span>`,
        `<input type="text" class="input" data-var="${escapeHtml(v)}" value="${escapeHtml(c.inputs?.[v] || "")}" placeholder="${escapeHtml(flow?.notes?.[v] || "")}">`,
        flow?.notes?.[v] || "填进流程的这个变量")).join("")}
      ${field("什么时候", `<div class="seg" data-c="when">
          <button type="button" data-v="signal" class="${now === "signal" ? "on" : ""}" ${c.signal ? "" : "disabled title=\"还没框提示的位置：在「加一个监控」时框\""}>有提示时</button>
          <button type="button" data-v="timer" class="${now === "timer" ? "on" : ""}">定时</button>
          <button type="button" data-v="always" class="${now === "always" ? "on" : ""}" ${flow?.read_only ? "" : "disabled title=\"只给一直开着的窗口用：这个流程每次要先点开，会动鼠标\""}>一直监控</button></div>`,
        "有提示时：截图看提示那一块变没变，变了才去检查。一直监控：一直开着的窗口只截图，你用着电脑也照常检查。要先点开的，只在你不用电脑时才去检查")}
      ${now === "timer" ? field("每隔", `<input type="number" class="input" data-c="every_minutes" min="5" max="1440" value="${c.every_minutes}"><span class="muted">分钟检查一次</span>`) : ""}
      ${now === "always" ? field("每隔", `<input type="number" class="input" data-c="every_seconds" min="10" max="600" value="${c.every_seconds}"><span class="muted">秒检查一次</span>`) : ""}
    </div>
    <div class="danger-zone">
      <span><b>删除这个监控</b><small>它的监控记录一起删；流程不动</small></span>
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
      toast(d.summary.paused ? "暂停了：先不监控这个" : "继续盯着：这次只记下现在的内容，暂停期间的不算新的", "info");
    }
  } else if (act === "read") {
    if (await attempt(() => api("POST", api_("/read")))) setState({ queued: true, mine: true });
  } else if (act === "cancel") {
    const d = await attempt(() => api("POST", api_("/cancel")));
    if (d) {
      setState(null);
      toast(d.snoozed ? "这次不检查了：10 分钟内不再自动检查，要检查就点「现在检查一次」" : "这次不检查了", "info");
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
  if (Q.has("new")) return;
  if (ev.type === "monitor_state" && ev.key === M.key && M.d) return setState(ev.state);
  if (ev.type === "monitor_run" && ev.key === M.key) {
    M.sel = 0;
    load();
    if (!ev.ok) toast(human(ev.reason) || "没检查成", true);
    else toast(ev.new ? `发现 ${ev.new} 条新的` : "检查完了，没有新的", "info");
  }
}, () => M.d && load());

function setState(st) {
  M.d.summary.state = st;
  M.stateAt = Date.now();
  renderBar();
}
// 等你停手的倒计时：服务端每几秒才报一次，中间这页自己往下数
setInterval(() => {
  if (M.d?.summary.state?.wait && !document.hidden) renderBar();
}, 1000);

// ---------------- 加一个监控（/monitor?new=1&app=qq[&flow=…&name=…]） ----------------
// 一步一步来：盯什么 › 找到它 › 读哪里 › 怎么算新的 › 什么时候读。不录制：
// 「找到它」和新建流程一样，点一下目标窗口（或从列表选）= 截一张图。「读哪里」在截图上拖一下 = 框要读的，
// 点一下 = 真的去点开它（要读的群还藏在列表里），再截一张新图；点过的记进流程，以后每次读之前照着点（按名字找）。
// 「什么时候读 › 有提示时」可以挑一路截过的画面或别的窗口，在上面点红点。
// 难懂的选项都配一张小图（.mini），文字只留一句。「用已有的流程」直接跳到「什么时候读」。

const Q = new URLSearchParams(location.search);
const STEPS = ["盯什么", "找到它", "监控哪一块", "怎么算新的", "什么时候检查"];
const N = { app: Q.get("app"), name: Q.get("name") || "", flow: Q.get("flow"), step: Q.get("flow") ? 4 : 0,
  existing: !!Q.get("flow"), useExisting: false, pickFlow: null, inputs: {}, info: null,
  windows: null, picking: false, flowId: null, detail: null, opening: false, sigIdx: 0, extra: [],
  win: "main", frame: "latest", whole: false, region: null, preview: null,
  newAt: "bottom", readOnly: false, when: "signal", every: 60, seconds: 15, signal: null };

async function loadNew() {
  // 用已有的流程：按流程名；这一页刚录好的：还是草稿，按草稿 id（点「完成」才进流程库）
  const sel = N.existing ? `&flow=${encodeURIComponent(N.flow)}` : N.step === 4 && N.flowId ? `&draft=${encodeURIComponent(N.flowId)}` : "";
  N.info = await attempt(() => api("GET", `/api/monitors/new?app=${encodeURIComponent(N.app)}${sel}`));
  if (!N.info) return;
  if (sel) {
    N.sigIdx = 0;
    N.signal = N.info.signal?.region || null;
    N.readOnly = !!N.info.flow?.read_only;
    if (!N.signal && N.when === "signal" && !N.info.signal) N.when = "timer";  // 没有画面可以点提示：默认定时
  }
  renderNew();
}

// 一个选项：短标题 + 最多一句话 + 右边一张小图；extra 是选中后跟着的东西（画面、输入框）
function choice(on, attrs, title, line, pic = "", extra = "") {
  return `<button type="button" class="choice ${pic ? "pic" : ""} ${on ? "on" : ""}" ${attrs}><span class="choice-dot"></span>
    <span class="choice-text"><b>${title}</b>${line ? `<small>${line}</small>` : ""}${extra}</span>${pic}</button>`;
}

// 小图：一看就知道这个选项说的是什么（都用设计变量画，深浅色都对）
const mini = (body, cls = "") => `<span class="mini ${cls}" aria-hidden="true">${body}</span>`;
const mwin = (body, cls = "", bodyCls = "") => `<span class="mini-win ${cls}"><i class="mini-title"></i><span class="mini-body ${bodyCls}">${body}</span></span>`;
const mline = (w, cls = "") => `<i class="mini-line ${cls}" style="width:${w}%"></i>`;
const mrow = (cls = "", extra = "") => `<i class="mini-row ${cls}"><i class="mini-av"></i>${mline(55)}${extra}</i>`;
const mptr = (x, y) => `<svg class="mini-ptr" style="left:${x}px;top:${y}px" viewBox="0 0 16 18"><path d="M2 1L2 14L5.5 10.5L8 16L10 15L7.5 9.8L12.5 9.8Z"/></svg>`;
const mtag = `<b class="mini-tag">新</b>`;
const bubbles = mline(55) + mline(40) + mline(48, "me") + mline(35);
const PIC = {
  part: mini(mwin(bubbles + `<i class="mini-input"></i>`) + `<i class="mini-frame" style="left:12px;right:12px;top:22px;bottom:24px"></i>`),
  whole: mini(mwin(bubbles + `<i class="mini-input"></i>`) + `<i class="mini-frame" style="left:6px;right:6px;top:6px;bottom:6px"></i>`),
  bottom: mini(mwin(mline(55) + mline(42, "me") + mline(50) + `<i class="mini-new">${mline(60, "new")}${mtag}</i>`, "", "end")),
  top: mini(mwin(mrow("hl", mtag) + mrow() + mrow())),
  any: mini(mwin(mrow("", `<i class="mini-like">♥</i>`) + mrow("hl", mtag) + mrow("", `<i class="mini-like">♥</i>`))),
  badge: mini(mwin(mrow() + mrow("", `<i class="mini-badge"></i>`) + mrow() + mrow()) + mptr(94, 34)),
  timer: mini(`<span class="mini-ico big">${icon("clock")}</span>`),
  live: mini(mwin(mline(50) + mline(65) + mline(40) + mline(58, "new"), "live", "end") + `<span class="mini-ico">${icon("refresh")}</span>`),
};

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
        <span class="mp-text"><b><span class="mp-app">${escapeHtml(N.info.app_title)}</span><span class="mp-sep">›</span>加一个监控</b>
          <small>新的监控</small></span></span>
    </div>`;
  $("#mon-main").className = "mon-new-page";
  const screen = [whatStep, findStep, whereStep, newStep, whenStep][N.step]();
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
      用已有的流程</label>
    ${N.useExisting ? `<div class="fields">${field("流程", `<select class="input" id="n-flow">${flows.map((f) =>
      `<option value="${escapeHtml(f.stem)}" ${f === pick ? "selected" : ""}>${escapeHtml(f.name)}</option>`).join("")}</select>`)}${vars}</div>` : ""}` : "";
  return `<h2>盯什么</h2>
    <label for="n-name">随便起个名字</label>
    <input id="n-name" class="input" value="${escapeHtml(N.name)}" placeholder="比如：周末徒步群 · 新消息">
    ${existing}
    ${foot(`<button type="button" class="btn primary" data-act="next">${N.useExisting ? "下一步：什么时候检查 →" : "下一步 →"}</button>`)}`;
}

// ② 找到它：和新建流程一样，点一下目标窗口（或从列表选一个）= 截一张图，进「读哪里」。
// 列表不放「刷新」：切回这个页面时自己刷新
function winItem(w, attrs) {
  return `<button type="button" class="win-item" ${attrs}>
    <span class="avatar">${escapeHtml(((w.title || w.app)[0] || "?").toUpperCase())}</span>
    <span><span class="t">${escapeHtml(w.title || w.app)}${w.minimized ? `<span class="tag">已最小化</span>` : ""}</span>
      <span class="s">${escapeHtml(w.app)} · ${w.width} × ${w.height}</span></span></button>`;
}

function findStep() {
  const app = escapeHtml(N.info.app_title);
  const known = N.info.window?.app?.toLowerCase();
  const own = (N.windows || []).filter((w) => !known || w.app.toLowerCase() === known);
  const list = N.windows === null ? `<div class="win-empty">正在列出开着的窗口…</div>`
    : own.length ? own.map((w) => winItem(w, `data-win="${N.windows.indexOf(w)}"`)).join("")
    : `<div class="win-empty">${app} 现在没有开着的窗口：先打开它</div>`;
  return `<h2>找到它</h2>
    <button type="button" class="pick-card ${N.picking ? "waiting" : ""}" data-act="pick" ${N.picking ? "disabled" : ""}>
      <span class="pick-ico">${icon("pointer")}</span>
      <span><b>${N.picking ? "正在等你点击…" : "点一下目标窗口"}</b>
        <small>${N.picking ? `切到 ${app} 的窗口点一下就行` : "或者从下面选一个"}</small></span>
    </button>
    <div class="win-list">${list}</div>
    ${foot(prevBtn(N.picking))}`;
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
  const shot = url ? `<div class="signal-shot read-shot ${N.whole ? "whole" : ""}" id="read-shot"><img src="${url}" alt="要监控的画面" draggable="false">
      ${r ? `<div class="read-box" style="${box}"></div>` : ""}</div>` : `<p class="muted">没有这个窗口的画面</p>`;
  const blocks = N.preview === null ? `<p class="muted">正在预览…</p>`
    : N.preview.error ? `<p class="bad-text">${escapeHtml(N.preview.error)}</p>`
    : N.preview.length ? `<ol class="read-blocks">${N.preview.map((b) => `<li class="${b.kind}">${escapeHtml(b.kind === "image" ? "[图片]" : b.text)}</li>`).join("")}</ol>`
    : `<p class="muted">这块里没看到字：换一块试试</p>`;
  // 点开过的（以后每次读之前照着点）：最后一个可以去掉
  const clicks = N.detail.flow.steps.filter((x) => x.action === "click");
  const chips = clicks.length ? `<div class="open-chips"><span class="muted">先点开</span>${clicks.map((x, i) => `<span class="open-chip">${
    escapeHtml(x.text_target?.text || "这里")}${i === clicks.length - 1 && !N.opening
    ? `<button type="button" class="chip-x" data-act="undo-open" aria-label="去掉这一下">${icon("x")}</button>` : ""}</span>`).join("")}</div>` : "";
  return `<h2>监控哪一块</h2>
    <div class="choice-row">
      ${choice(!N.whole, 'data-whole="0"', "框一块", "", PIC.part)}
      ${choice(N.whole, 'data-whole="1"', "整个窗口", "", PIC.whole)}
    </div>
    <div class="read-hint"><span><i class="hint-drag"></i>拖一下 = 框要监控的</span><span>${icon("pointer")}点一下 = 点开它</span></div>
    ${chips}
    <div class="mon-read">
      <div>${shot}${N.opening ? `<div class="mon-opening">${icon("pointer")}正在点开…</div>` : ""}</div>
      <div class="mon-read-try"><b>预览${Array.isArray(N.preview) ? `：${N.preview.length} 条` : ""}</b>${blocks}</div>
    </div>
    ${foot(prevBtn(), `<button type="button" class="btn primary" data-act="next" ${r ? "" : "disabled"}>下一步 →</button>`)}`;
}

// ④ 怎么算新的
function newStep() {
  return `<h2>怎么算新的</h2>
    ${choice(N.newAt === "bottom", 'data-new="bottom"', "新的在下面", "聊天记录", PIC.bottom)}
    ${choice(N.newAt === "top", 'data-new="top"', "新的在上面", "朋友圈、动态", PIC.top)}
    ${choice(N.newAt === "any", 'data-new="any"', "没见过的就算", "按热度排的评论", PIC.any)}
    ${foot(prevBtn(), `<button type="button" class="btn primary" data-act="next">下一步 →</button>`)}`;
}

// ⑤ 什么时候读
// 「有提示时」可以挑的画面：一路点开时经过的、要读的那个，再加上「别的窗口」截来的
function sigFrames() {
  return [...(N.info.frames || []), ...N.extra];
}

function sigFrame() {
  return sigFrames()[N.sigIdx] || null;
}

function whenStep() {
  const frames = sigFrames(), sig = sigFrame();
  const r = N.signal;
  const box = sig && r ? `left:${(r.x / sig.width) * 100}%;top:${(r.y / sig.height) * 100}%;width:${(r.w / sig.width) * 100}%;height:${(r.h / sig.height) * 100}%` : "";
  const thumbs = `<div class="sig-thumbs">${frames.map((f, i) => `<button type="button" class="sig-thumb ${i === N.sigIdx ? "on" : ""}" data-sig="${i}">
      <img src="${f.url}" alt="" draggable="false"><small>${escapeHtml(f.label)}</small></button>`).join("")}
    <button type="button" class="sig-thumb add" data-act="sig-other" ${N.picking ? "disabled" : ""}><span>${icon("plus")}</span>
      <small>${N.picking ? "去点一下…" : "别的窗口"}</small></button></div>`;
  const shot = sig ? `<div class="signal-shot" id="signal-shot"><img src="${sig.url}" alt="画面" draggable="false">
      ${r ? `<div class="signal-box" style="${box}"></div>` : ""}</div>
      ${r ? "" : `<small class="muted">在图上点一下红点、未读数</small>`}` : "";
  const from = N.existing ? `<p class="muted">「${escapeHtml(N.name || N.info.flow?.name || "")}」用流程「${escapeHtml(N.info.flow?.name || N.flow)}」去检查</p>` : "";
  return `<h2>什么时候检查</h2>${from}
    ${choice(N.when === "signal", 'data-when="signal"', "有提示时", "红点、未读数变了就去检查", PIC.badge)}
    ${N.when === "signal" ? `<div class="choice-below">${thumbs}${shot}</div>` : ""}
    ${choice(N.when === "timer", 'data-when="timer"', "定时",
      `每 <input type="number" class="input every" id="n-every" min="5" max="1440" value="${N.every}"> 分钟`, PIC.timer)}
    ${choice(N.when === "always", `data-when="always" ${N.readOnly ? "" : "disabled"}`, "一直监控",
      N.readOnly ? `每 <input type="number" class="input every" id="n-seconds" min="10" max="600" value="${N.seconds}"> 秒` : "只给一直开着的窗口",
      PIC.live)}
    ${foot(prevBtn(), `<button type="button" class="btn primary" data-act="create" ${N.when === "signal" && !r ? "disabled" : ""}>${icon("plus")}完成，开始盯着</button>`)}`;
}

// ---- 每一步的动作 ----

async function newFlow(w, keepSteps = true) {
  // 读的流程叫「读「名字」」，先是草稿：点「完成」才进流程库，中途不做了不会在流程页留下半成品；
  // 上次没做完的同名草稿接着用。「一直开着」直接读：不要上次录到的点击
  const d = await attempt(() => api("POST", "/api/monitors/flow", { app: N.app, name: N.name, window_app: w.app,
    title: w.match_title, width: w.width, height: w.height, keep_steps: keepSteps }));
  if (!d) return false;
  N.flowId = d.id;
  N.detail = d;
  return true;
}

// 和新建流程一样：顶上一条提示，等你切过去点一下目标窗口
async function pickWindow() {
  N.picking = true;
  renderNew();
  const banner = document.createElement("div");
  banner.className = "pick-banner";
  banner.innerHTML = `${icon("pointer")}现在切到 ${escapeHtml(N.info.app_title)}，点一下要盯的那个窗口（20 秒内）`;
  document.body.append(banner);
  try {
    return await attempt(() => api("POST", "/api/windows/pick"));
  } finally {
    banner.remove();
    N.picking = false;
  }
}

async function loadWindows() {
  N.windows = (await attempt(() => api("GET", "/api/windows"))) || [];
  if (N.step === 1) renderNew();
}

// 选好窗口（点了或者从列表选的）：建草稿流程（建的时候截一张图），进「读哪里」
async function choose(w) {
  if (!w || !(await newFlow(w, false))) return renderNew();
  N.win = "main";
  goWhere();
}

// 在截图上点了一下：真的去点开它，换成点开以后的新图（可能是弹出来的另一个窗口）
async function openAt(p) {
  if (N.opening) return;
  N.opening = true;
  renderNew();
  const d = await attempt(() => api("POST", "/api/monitors/open-step", { flow_id: N.flowId, x: p.x, y: p.y, win: N.win }));
  N.opening = false;
  if (!d) return renderNew();
  N.detail = d;
  N.win = d.win;
  goWhere();
}

async function undoOpen() {
  const d = await attempt(() => api("POST", "/api/monitors/open-step/undo", { flow_id: N.flowId }));
  if (!d) return;
  N.detail = d;
  N.win = d.win;
  goWhere();
}

// 进「读哪里」：画面用这个窗口最新的样子；默认框最宽、有字的那一栏（聊天区），认不出来就框中间一大块
async function goWhere() {
  N.step = 2;
  N.whole = false;
  N.frame = N.detail.frames.latest?.[N.win] ? "latest" : "reference";
  const s = winSize();
  N.region = { x: 0, y: Math.round(s.height * 0.12), w: s.width, h: Math.round(s.height * 0.7) };
  N.preview = null;
  renderNew();
  const d = await attempt(() => api("POST", `/api/flows/${N.flowId}/read-suggest`, { frame: N.frame, win: N.win === "main" ? null : N.win }));
  if (d?.region) N.region = d.region;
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
  N.readOnly = d.read_only;
  N.when = "signal";
  N.step = 4;
  history.replaceState(null, "", `/monitor?new=1&app=${encodeURIComponent(N.app)}&name=${encodeURIComponent(N.name)}`);
  loadNew();
}

async function createMonitor() {
  const d = await attempt(() => api("POST", "/api/monitors", { app: N.app, name: N.name || N.info.flow?.name || "新监控",
    flow: N.existing ? N.flow : null, flow_id: N.existing ? null : N.flowId, inputs: N.inputs, signal: N.when === "signal" ? N.signal : null,
    signal_win: sigFrame()?.win || null, signal_window: sigFrame()?.window || null, every_minutes: N.every,
    every_seconds: N.when === "always" ? N.seconds : null }));
  if (d) location.href = `/monitor?key=${encodeURIComponent(d.key)}`;
}

async function onNewClick(e) {
  if (e.target.closest("input, #signal-shot, #read-shot")) return;
  const win = e.target.closest("[data-win]");
  if (win) return choose(N.windows[+win.dataset.win]);
  const th = e.target.closest("[data-sig]");
  if (th) {
    N.sigIdx = +th.dataset.sig;
    N.signal = sigFrame()?.region || null;
    return renderNew();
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
        if (N.windows === null) loadWindows();
      } else if (N.step === 2) N.step = 3;
      else if (N.step === 3) return saveRead();
      return renderNew();
    case "prev":
      N.step = N.existing && N.step === 4 ? 0 : N.step === 4 ? 3 : N.step - 1;
      if (N.step === 0) N.existing = false;
      if (N.step === 1 && N.windows === null) loadWindows();
      return renderNew();
    case "pick":
      return choose(await pickWindow());
    case "undo-open":
      return undoOpen();
    case "sig-other": {  // 提示在别的窗口：去点一下它，截一张它现在的样子
      const w = await pickWindow();
      const f = w && (await attempt(() => api("POST", "/api/monitors/signal-frame", w)));
      if (f) {
        N.extra.push(f);
        N.sigIdx = sigFrames().length - 1;
        N.signal = null;
      }
      return renderNew();
    }
    case "create":
      return createMonitor();
  }
}

// 在画面上拖一块（换算成窗口里的点）；只点一下：读取区域不算，信号区域就在点的地方放一小块（点一下那个提示）
function dragBox(e, el, size, set, onDone, tap, noDraw = false) {
  e.preventDefault();
  const rect = el.getBoundingClientRect();
  const pt = (ev) => ({ x: Math.max(0, Math.min(size.width, ((ev.clientX - rect.left) / rect.width) * size.width)),
    y: Math.max(0, Math.min(size.height, ((ev.clientY - rect.top) / rect.height) * size.height)) });
  const a = pt(e);
  let r = null;
  const move = (ev) => {
    const p = pt(ev);
    r = { x: Math.round(Math.min(a.x, p.x)), y: Math.round(Math.min(a.y, p.y)), w: Math.round(Math.abs(p.x - a.x)), h: Math.round(Math.abs(p.y - a.y)) };
    const box = !noDraw && el.querySelector(".signal-box, .read-box");
    if (box) Object.assign(box.style, { left: `${(r.x / size.width) * 100}%`, top: `${(r.y / size.height) * 100}%`,
      width: `${(r.w / size.width) * 100}%`, height: `${(r.h / size.height) * 100}%` });
  };
  const up = () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    if (r && r.w >= 8 && r.h >= 8) {
      set(r);
      onDone();
    } else if (tap) {  // 只点了一下：信号区域放一小块；读取区域是「点开它」（返回 null，自己处理）
      const t = tap(a);
      if (t) {
        set(t);
        onDone();
      }
    }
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
    if (sig && sigFrame()) {
      const s = sigFrame();
      return dragBox(e, sig, s, (r) => { N.signal = r; }, renderNew, (p) => ({
        x: Math.round(Math.max(0, Math.min(s.width - TAP_W, p.x - TAP_W / 2))), y: Math.round(Math.max(0, Math.min(s.height - TAP_H, p.y - TAP_H / 2))),
        w: Math.min(TAP_W, s.width), h: Math.min(TAP_H, s.height) }));
    }
    const rd = e.target.closest("#read-shot");
    // 拖一下 = 框要读的（整个窗口时不框）；点一下 = 点开它
    if (rd && !N.opening) dragBox(e, rd, winSize(), (r) => { if (!N.whole) N.region = r; }, () => { if (!N.whole) tryRead(); },
      (p) => { openAt(p); return null; }, N.whole);
  });
  // 「找到它」的窗口列表：切回这个页面时自己刷新（不放「刷新」按钮）
  window.addEventListener("focus", () => {
    if (N.step === 1 && !N.picking) loadWindows();
  });
  loadNew();
} else if (M.key) load();
else location.href = "/apps";

// 急停：监控检查时也会动鼠标（先点开群），和编辑器一样随时能停
$("#btn-panic")?.addEventListener("click", async () => {
  const r = await attempt(() => api("POST", "/api/panic"));
  if (r) toast(r.cancelled_queued ? `已急停，另外取消了 ${r.cancelled_queued} 个排队中的任务` : "已急停", "info");
});
