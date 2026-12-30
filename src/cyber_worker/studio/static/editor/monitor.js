// 工作流编辑页：「监控」步骤和它的自动运行：框区域、试读、触发方式，「运行」里每次读到了什么
"use strict";

let monitorTourChecked = false;
function maybeMonitorTour() {
  if (monitorTourChecked || S.workflow?.steps[S.selected]?.action !== "read") return;
  monitorTourChecked = true;
  if (!Tour.seen("cw.tour.monitor")) requestAnimationFrame(startMonitorTour);
}

// 「监控」步骤只有 3 行：盯谁、监控区域、触发方式（新内容在哪不用选：没见过的就是新的）；不常用的（检查间隔、触发区域）收进「更多」，
// 说明放 ⓘ 和新手引导里
// 读到的一条：谁说了什么（名字在上、内容在下）；没有头像的地方（群公告）只有字
function readItem(b) {
  if (!b.who) return `<li class="${b.kind}">${escapeHtml(b.text)}</li>`;
  return `<li class="said"><b class="who">${escapeHtml(b.who)}</b><span class="${b.kind}">${escapeHtml(b.text)}</span></li>`;
}

function readFields(s) {
  const tried = S.readPreview?.id === s.id ? S.readPreview : null;
  const list = tried?.error ? `<span class="loc-status warn">${escapeHtml(tried.error)}</span>`
    : tried?.blocks ? (tried.blocks.length
      ? `<ol class="read-blocks">${tried.blocks.map(readItem).join("")}</ol>`
      : `<span class="loc-status warn">这一块里没认出东西：换一张画面，或者重新框</span>`)
    : tried ? `<span class="loc-status muted">正在读…</span>` : "";
  const a = autoOf(S.workflow.auto) || AUTO_DEFAULT;
  const seg = (key, items) => `<div class="seg">${items.map(([v, t, off]) => `<button type="button" data-ui="input" data-auto-when="${v}"
      class="${a.when === v ? "on" : ""}" ${off ? `disabled title="${off}"` : ""}>${t}</button>`).join("")}</div>`;
  return field("监控区域", `<span class="state-chip area" title="画面上青色虚线框">${icon("scan")}已设置</span>
        <button type="button" class="btn sm" data-ui="input" data-read-region>${icon("scan")}重新框选</button>`,
      "框住会出新内容的地方，比如聊天区、动态列表、评论区")
    + field("触发方式", seg("when", [["signal", "画面变化"], ["every", "定时"],
        ["live", "实时", readOnlyWorkflow() ? "" : "需要先点开的工作流会动鼠标，不能实时"]]),
      "画面变化：监控区域有变化时识别；定时：按间隔识别；实时：每隔几秒识别一次")
    + field("", `<button type="button" class="btn sm" data-ui="view" data-read-try>${icon("eye")}测试识别</button>
        ${tried?.blocks ? `<span class="muted">读到 ${tried.blocks.length} ${tried.blocks.some((b) => b.who) ? "条消息" : "段"}</span>` : ""}`)
    + (list ? `<div class="read-preview">${list}</div>` : "");
}

// 「更多」里的：检查间隔（定时 / 实时）或保底检查（画面变化）、触发区域
function readMore() {
  const a = autoOf(S.workflow.auto) || AUTO_DEFAULT;
  const minutes = `<input type="number" class="input num" data-auto="every_minutes" min="5" max="1440" value="${a.every_minutes}">`;
  return [
    a.when === "live" ? ["检查间隔", `每 <input type="number" class="input num" data-auto="every_seconds" min="10" max="600" value="${a.every_seconds}"> 秒`]
      : a.when === "every" ? ["检查间隔", `每 ${minutes} 分钟`]
      : ["保底检查", `每 ${minutes} 分钟`, "画面一直没有变化时，也按这个间隔识别一次"],
    ...(a.when === "signal" ? [["触发区域", a.signal
      ? `<span class="state-chip sig" title="画面上橙色虚线框">${icon("pointer")}已设置<button type="button" class="chip-x" data-ui="input" data-ui="input" data-auto-signal-clear aria-label="不用触发区域了">${icon("x")}</button></span>
         <button type="button" class="btn sm" data-ui="input" data-auto-signal>${icon("pointer")}重新选择</button>`
      : `<button type="button" class="btn sm" data-ui="input" data-auto-signal>${icon("pointer")}在画面上选择</button>`,
      "可选：新消息提示在固定位置（比如图标上的红点）时设置；不设置就看监控区域"]] : []),
  ];
}

// 试读：用画布上正显示的画面读一遍框出的那块
async function tryRead() {
  const s = S.workflow.steps[S.selected];
  S.readPreview = { id: s.id };
  render();
  try {
    const d = await api("POST", `/api/workflows/${S.id}/read-preview`, { ...frameParams(), x: s.x, y: s.y, w: s.w, h: s.h });
    if (S.readPreview?.id === s.id) S.readPreview = { id: s.id, blocks: d.blocks };
  } catch (e) {
    if (S.readPreview?.id === s.id) S.readPreview = { id: s.id, error: e.message };
  }
  render();
}

function setReadRegion(r) {
  setAnchorMode(false);
  const i = S.selected;
  if (S.workflow?.steps[i]?.action !== "read") return;
  S.readPreview = null;
  mutate((sc) => Object.assign(sc.steps[i], { x: r.x, y: r.y, w: r.w, h: r.h }));
}

// ---------------- 自动运行（「监控」这一步下面的卡片；「运行」里看每次读到了什么） ----------------
// 带「监控」步骤、不会发送的工作流可以自己隔一阵去看一次：读到的和上次比，多出来的就是新的。
// 盯几个群：把「点开它」那一步按的字换成变量，每个群各跑各的、各记各读到哪

const TAP_W = 44, TAP_H = 32;  // 在画面上点一下红点：以点的地方为中心框这么大一块
const AUTO_DEFAULT = { on: true, when: "signal", every_minutes: 30, every_seconds: 30, signal: null, signal_win: null, var: null, targets: [] };
const autoOf = (a) => (a ? { ...AUTO_DEFAULT, ...a } : null);
const hasRead = () => !!S.workflow?.steps.some((s) => s.action === "read");
const readOnlyWorkflow = () => !!S.workflow?.steps.length && S.workflow.steps.every((s) => s.action === "read" || s.action === "wait");
// 后台用的编号前缀：「应用/工作流文件名」（监控事件的 key 是它，盯几个群的后面再接「#群名」）
const autoKey = () => {
  const [platform, , ...rest] = (S.id || "").split("/");
  return `${platform}/${rest.join("/").replace(/\.yaml$/, "")}`;
};
const ofThisWorkflow = (key) => !!S.id && (key === autoKey() || key.startsWith(`${autoKey()}#`));

// 「点开它」那一步：「监控」前面最后一个按文字找的点击 / 悬停（点开哪个群）
function openStep() {
  const r = S.workflow.steps.findIndex((s) => s.action === "read");
  for (let i = r - 1; i >= 0; i--) {
    const s = S.workflow.steps[i];
    if ((s.action === "click" || s.action === "hover") && locateMode(s) === "text" && s.text_target?.text) return i;
  }
  return -1;
}

// 盯的是谁（只用来给「监控」这一步起名字）：老工作流里盯几个的是自动运行里的名字；只盯一个的，是「监控」这一步
// 按名字点开的那个（老工作流），或者前面那一步点开的。界面上已经不填「盯谁」了：一个群开一个窗口，框住聊天区就行
function whoList() {
  const a = autoOf(S.workflow?.auto);
  if (a?.var) return a.targets;
  const read = S.workflow?.steps.find((s) => s.action === "read");
  if (read?.find && !HAS_VAR.test(read.find)) return [read.find];
  const i = S.workflow ? openStep() : -1;
  return i >= 0 && !HAS_VAR.test(S.workflow.steps[i].text_target.text) ? [S.workflow.steps[i].text_target.text] : [];
}

// 「监控」步骤叫什么：盯的那个（几个的写「等 N 个」），没有就写窗口名
function readSummary(s) {
  const names = whoList();
  return names.length ? `监控「${names[0]}」${names.length > 1 ? `等 ${names.length} 个` : ""}` : `监控「${windowLabel(s.win || null)}」这块`;
}

// 「监控」步骤下面的自动运行开关：一行，图标、名字、现在的情况、开关
function autoSection() {
  if (!hasRead()) return "";
  const a = autoOf(S.workflow.auto);
  const sends = S.workflow.steps.some((s) => s.sends);
  const last = S.auto?.summary?.last;
  const status = sends ? "会发送东西的工作流不能自动运行"
    : a?.on ? `开着${last ? ` · ${atText(last.at)} 看过` : " · 还没看过"}` : a ? "暂停中" : "关着：只在你点「执行」时跑";
  return `<div class="auto-bar ${a?.on ? "on" : ""}">
      <span class="auto-ico">${icon("auto")}</span>
      <span class="auto-title"><b>自动运行</b><small>${status}</small></span>
      <label class="switch" title="${a?.on ? "关掉 = 暂停" : "打开：自己隔一阵去看一次"}"><input type="checkbox" data-ui="input" data-auto="on" ${a?.on ? "checked" : ""} ${sends ? "disabled" : ""} aria-label="自动运行"><span></span></label>
    </div>`;
}

function setAuto(fn) {
  mutate((sc) => {
    const a = autoOf(sc.auto) || { ...AUTO_DEFAULT };
    fn(a);
    sc.auto = a;
  });
}

function setSignal(r) {
  setAnchorMode(false);
  const box = r.tap ? { x: Math.max(0, round1(r.x - TAP_W / 2)), y: Math.max(0, round1(r.y - TAP_H / 2)), w: TAP_W, h: TAP_H }
    : { x: r.x, y: r.y, w: r.w, h: r.h };
  const win = frameWin();
  setAuto((a) => Object.assign(a, { signal: box, signal_win: win && win !== "main" ? win : null }));
  toast("好了：这一块变了才去读", "info");
}

$("#pane-step").addEventListener("change", (e) => {
  const el = e.target.closest("[data-auto]");
  if (!el) return;
  const k = el.dataset.auto;
  if (k === "on") {
    if (!S.workflow.auto) {
      mutate((sc) => { sc.auto = { ...AUTO_DEFAULT }; });
      toast("自动运行打开了：第一次只记下现在的内容，以后多出来的才算新的", "info");
    } else setAuto((a) => { a.on = el.checked; });
  } else {
    const [lo, hi] = k === "every_minutes" ? [5, 1440] : [10, 600];
    const v = Math.min(hi, Math.max(lo, Math.round(+el.value || lo)));
    setAuto((a) => { a[k] = v; });
  }
});
$("#pane-step").addEventListener("click", (e) => {
  const when = e.target.closest("[data-auto-when]");
  if (when && !when.disabled) return setAuto((a) => { a.when = when.dataset.autoWhen; });
  if (e.target.closest("[data-auto-signal]")) {
    setAnchorMode(true, "signal");
    syncStage();
    return;
  }
  if (e.target.closest("[data-auto-signal-clear]")) return setAuto((a) => Object.assign(a, { signal: null, signal_win: null }));
});

// ---- 「运行」里：每次读到了什么 ----

const atText = (at) => {
  const today = new Date().toLocaleDateString("sv-SE");
  return at.slice(0, 10) === today ? at.slice(11, 16) : `${at.slice(5, 10)} ${at.slice(11, 16)}`;
};

async function loadAuto() {
  if (!S.id || !S.workflow?.auto || !hasRead() || S.id.startsWith("_draft/")) {
    S.auto = null;
    return renderAuto();
  }
  const id = S.id;
  const d = await api("GET", `/api/monitors/workflow/${id}`).catch(() => null);
  if (S.id !== id) return;
  S.auto = d;
  renderAuto();
}

function renderAuto() {
  const box = $("#auto-box");
  const a = autoOf(S.workflow?.auto), d = S.auto;
  box.hidden = !a || !d;
  $("#run-hint").hidden = !box.hidden;  // 「先空跑再执行」是给会发送的工作流说的；自动运行的只读不发
  if (box.hidden) return;
  const st = Object.values(d.states || {})[0];
  const status = st?.blocked ? st.blocked : st?.wait ? `等你停手再读（还要 ${st.wait} 秒）` : st ? "正在读…"
    : !a.on ? "自动运行暂停中" : d.paused_all ? "自动运行已全部暂停"
    : `自动运行中${d.summary?.last ? ` · ${atText(d.summary.last.at)} 读过` : ""}`;
  const many = a.var && a.targets.length > 1;
  const show = many && a.targets.includes(S.autoShow) ? S.autoShow : null;
  const counts = Object.fromEntries(a.targets.map((t) => [t, d.runs.filter((r) => r.target === t && r.ok).reduce((n, r) => n + r.new.length, 0)]));
  const runs = d.runs.filter((r) => !show || r.target === show).slice(0, 30);
  const row = (r) => {
    const right = !r.ok ? `<span class="bad-text">没读成：${escapeHtml(human(r.reason) || r.reason)}</span>`
      : r.first ? `<span class="muted">第一次：记下现在的</span>`
      : r.new.length ? `<span class="ok-text">新 ${r.new.length} 条</span>` : `<span class="muted">没有新的</span>`;
    const why = r.ok && r.new.length && !r.first ? (r.gap ? "和上次一条都对不上（可能一屏放不下了），这次看到的都算新的"
      : `这 ${r.new.length} 条上次没见过`) : "";
    return `<li class="auto-run ${r.new.length && r.ok && !r.first ? "fresh" : ""}" ${r.screenshot ? `data-shot="${escapeHtml(r.screenshot)}" title="点一下，中间画面换成这次的截图"` : ""}>
      <span class="auto-run-head"><b>${atText(r.at)}</b>${many && r.target ? `<span class="badge watch">${escapeHtml(r.target)}</span>` : ""}<span class="grow"></span>${right}</span>
      ${r.ok && !r.first && r.new.length ? `<span class="auto-new">${r.new.map((p) => `<span>${p.who ? `<b class="who">${escapeHtml(p.who)}</b>：` : ""}${escapeHtml(p.text)}</span>`).join("")}</span>` : ""}
      ${why ? `<small class="muted">${why}</small>` : ""}</li>`;
  };
  box.innerHTML = `
    <div class="auto-status"><span class="dot ${st ? "busy" : a.on && !d.paused_all ? "on" : ""}"></span><span class="grow">${status}</span>
      ${a.on && d.paused_all && !st ? `<button type="button" class="btn sm" data-command="monitor.pause_all" data-args='{"paused":false}'>${icon("play")}继续</button>` : ""}
      ${st ? `<button type="button" class="btn sm" data-command="monitor.cancel" data-args="${escapeHtml(JSON.stringify({ workflow: S.id }))}">${icon("x")}取消这次</button>`
        : `<button type="button" class="btn sm" data-command="monitor.read" data-args="${escapeHtml(JSON.stringify({ workflow: S.id }))}">${icon("eye")}现在读一次</button>`}</div>
    ${many ? `<div class="seg auto-filter">${[null, ...a.targets].map((t) => `<button type="button" data-ui="view" data-auto-show="${escapeHtml(t ?? "")}" class="${show === t ? "on" : ""}">${
      t ? `${escapeHtml(t)}${counts[t] ? ` <span class="ok-text">${counts[t]}</span>` : ""}` : "全部"}</button>`).join("")}</div>` : ""}
    ${runs.length ? `<ol class="auto-runs">${runs.map(row).join("")}</ol>`
      : `<p class="muted small">还没读过。${a.on ? "到时间会自己去读，" : ""}也可以点「现在读一次」。</p>`}`;
  hydrateIcons(box);
}

$("#auto-box").addEventListener("click", async (e) => {
  if (e.target.closest("[data-command]")) return;
  const f = e.target.closest("[data-auto-show]");
  if (f) {
    S.autoShow = f.dataset.autoShow || null;
    return renderAuto();
  }
  const li = e.target.closest("li[data-shot]");
  if (li) {
    S.shot = { url: li.dataset.shot, win: S.workflow.steps.find((s) => s.action === "read")?.win || null };
    S.win = S.shot.win;
    S.frame = "shot";
    showFrame();
  }
});


// 现在读一次 / 取消这次：编辑器里点的先存好再读（读的是存下来的工作流）
Commands.on("monitor.read", async (args) => {
  if (!(await ensureSaved())) return "";
  toast(await Commands.server("monitor.read", { workflow: args.workflow || S.id }), "info");
  return "";
});
Commands.on("monitor.cancel", async (args) => {
  await Commands.server("monitor.cancel", { workflow: args.workflow || S.id });
  loadAuto();
  return "";
});

// 「监控」这一步的新手引导：第一次选中它时自动开始。每张只有标题、一句话、一张小图
function startMonitorTour() {
  Tour.start([
    { el: "#pane-step [data-read-region]", title: "监控区域", body: "在画面上框住会出新内容的地方", pic: Pics.area() },
    { el: '#pane-step [data-auto-when="signal"]', title: "触发方式", body: "选「画面变化」就行", pic: Pics.when() },
  ], "cw.tour.monitor");
}
document.addEventListener("watch-change", () => S.id && loadAuto());  // 全部暂停 / 继续了
