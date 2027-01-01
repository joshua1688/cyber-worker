// 桌面应用的界面。消息约定在 app.html 开头
const post = (m) => window.webkit?.messageHandlers?.cw?.postMessage(m) ?? window.chrome?.webview?.postMessage(m);
const CARD = new URLSearchParams(location.search).get("view") === "card";
document.body.className = CARD ? "card" : "window";

const P = {
  folder: "M3.500 7a1.500 1.500 0 0 1 1.500-1.500h4l2 2h8A1.500 1.500 0 0 1 20.500 9v8.500A1.500 1.500 0 0 1 19 19H5a1.500 1.500 0 0 1-1.500-1.500z",
  hand: "M6 4l12 8-5 1.5L10.5 19z",
  eye: "M3 12s3.500-6 9-6 9 6 9 6-3.500 6-9 6-9-6-9-6zM12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  kbd: "M3 7h18v10H3zM7 11h.01M11 11h.01M15 11h.01M8 14h8",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.500 2h-15zM10 20.5h4",
  go: "M7 17L17 7M9 7h8v8", pause: "M9 6v12M15 6v12", power: "M12 4v8M7 7a7 7 0 1 0 10 0",
  gear: "M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4", swap: "M5 9h13l-3-3M19 15H6l3 3",
  news: "M5 5h11v14H6a1 1 0 0 1-1-1zM16 9h3v8a2 2 0 0 1-3 2M8 9h5M8 12.5h5M8 16h3",
  film: "M4 6h16v12H4zM10 9.500l4.500 2.500-4.500 2.500z", chat: "M5 5h14v11h-8l-4 3v-3H5z",
  tv: "M4 7h16v11H4zM9 3l3 4 3-4", fire: "M12 3c1 4 5 6 5 11a5 5 0 0 1-10 0c0-2 1-3 2-4 0 2 1 3 2 3 1-3-1-6 1-10z",
  cut: "M6 8.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM6 20.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM8 8l12 9M8 16L20 7",
  star: "M12 3.500l2.600 5.400 5.900.800-4.300 4.100 1.050 5.900L12 16.850 6.750 19.700l1.050-5.900-4.300-4.100 5.900-.800z",
  list: "M9 6.500h11M9 12h11M9 17.500h11M4.500 6.500h.01M4.500 12h.01M4.500 17.500h.01", down: "M12 4v11M7.500 11l4.500 4.500 4.500-4.500M5 19.500h14",
  image: "M4 5h16v14H4zM4 16l5-5 4 4 2.500-2.500L20 17M15.500 9h.01", map: "M12 21s6.500-6 6.500-11a6.500 6.500 0 1 0-13 0c0 5 6.500 11 6.500 11zM12 12.500a2.500 2.500 0 1 0 0-5 2.500 2.500 0 0 0 0 5z",
  up: "M12 15V4M7.500 8.500L12 4l4.500 4.500M5 19.500h14", clock: "M12 3.500a8.500 8.500 0 1 0 0 17 8.500 8.500 0 0 0 0-17zM12 7.500V12l3 2",
  bulb: "M9 18.500h6M10 21h4M12 3a6 6 0 0 0-3.500 10.900c.6.5 1 1.200 1 2v.1h5v-.1c0-.8.4-1.500 1-2A6 6 0 0 0 12 3z",
  gift: "M4.500 11h15v9h-15zM3.500 7.500h17V11h-17zM12 7.500V20M12 7.500C9 7.500 7.500 6 8 4.500S11 4 12 7.500c1-3.500 3.500-4.500 4-3s-1 3-4 3z",
  phone: "M8 3h8a1.500 1.500 0 0 1 1.500 1.500v15A1.500 1.500 0 0 1 16 21H8a1.500 1.500 0 0 1-1.500-1.500v-15A1.500 1.500 0 0 1 8 3zM11 18h2",
  tag: "M4 4h8l8 8-8 8-8-8zM8 8h.01",
  check: "M5 12l5 5L20 7", alert: "M12 3L2 20h20zM12 10v4M12 17h.01", info: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 11v5M12 8h.01",
};
const ic = (n, s = 16) => `<svg width="${s}" height="${s}" viewBox="0 0 24 24" aria-hidden="true"><path d="${P[n] || P.chat}"/></svg>`;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const clock = (sec) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;

const TABS = [["home", "主页"], ["perms", "权限"], ["general", "通用"], ["about", "关于"]];
const NEEDED = [["ax", "hand", "键鼠控制", "替你点击、打字"], ["screen", "eye", "屏幕录制", "看见窗口里的画面"]];
const INPUT = ["input", "kbd", "键鼠检测", "你一动鼠标，它就停手"];
// 开了辅助功能，系统一般就让它知道你动没动鼠标键盘；没跟着开的才要单独开这一项
const needed = () => (S.perms.ax && !S.perms.input ? [...NEEDED, INPUT] : NEEDED);
const S = { perms: {}, phase: "off", data: null, tab: "home", at: 0 };
let checking = false;  // 正在查有没有新版本
const pending = {};  // 刚拨的开关：后台改好之前先照新的显示

const face = (cls = "", e = S.data?.portrait || "🤖") => `<div class="face ${cls}"><span>${esc(e)}</span></div>`;
const logo = (cls = "") => `<div class="face ${cls}"><img src="logo.png" alt=""></div>`;
const post_ = (m) => esc(JSON.stringify(m));
const btn = (cls, msg, inner, more = "") => `<button type="button" class="${cls}" data-post="${post_(msg)}" ${more}>${inner}</button>`;
const run = () => (S.phase === "up" ? S.data?.run : null);
const secOf = (r) => r.sec + (Date.now() - S.at) / 1000;
const name = () => S.data?.name || "赛博打工人";

function status() {  // [一句话, 要不要提醒色, 带不带计时]
  if (S.phase === "starting" || S.phase === "off") return ["正在打卡上班…"];
  if (S.phase === "closing") return ["正在收尾，马上下班…"];
  if (S.phase === "gone") return ["后台停了", true];
  if (S.phase === "failed") return ["没能上班", true];
  const r = run();
  if (r?.waiting) return ["在等你回答", true, true];
  if (r) return [r.title ? `正在${r.title}`.replace(/^正在正在/, "正在") : "正在想…", false, true];
  if (S.data && !S.data.model) return ["还没接模型，点这里选一个", true];
  const day = S.data?.daily || [];
  return [day.length && day.every((x) => x.status === "done") ? "今天的都做完了，舒服" : "待命中，随时喊我"];
}

function statusLine() {
  const [text, warn, timed] = status();
  const inner = `<i></i><span>${esc(text)}</span>${timed && !CARD ? `<time>· ${clock(secOf(run()))}</time>` : ""}`;
  const cls = `st${warn ? " warn" : ""}`;
  if (S.phase === "up" && S.data && !S.data.model) return btn(cls, { op: "open", path: "/apps?settings=llm" }, inner);
  if (run()) return btn(cls, { op: "open", path: "" }, inner);
  return `<p class="${cls}">${inner}</p>`;
}

// 没开的那几项，小字写怎么开。系统会弹窗的，前面几步并成「选项」，后面写弹窗里要点的那个按钮，和系统上的字一样；不弹窗的只要拨滑块。
// 通知点过不允许的，系统不再弹，也是拨滑块
const SLIDE = "系统设置 → 滑块 → 打开";
const REOPEN = "系统设置 → 选项 → 退出并重新打开";
const steps = (id) => ({ screen: REOPEN, input: REOPEN, files: REOPEN, notify: S.perms.notify_denied ? SLIDE : "系统设置 → 选项 → 允许" })[id] || SLIDE;
const pill = (ok, which) => (ok ? '<span class="pill yes">已开启</span>' : btn("pill", { op: "grant", which }, "去开启"));
const permRows = (rows) => `<ul class="list">${rows.map(([id, icon, title, why]) =>
  `<li><s class="${S.perms[id] ? "g" : ""}">${ic(icon, 18)}</s><div><b>${title}</b>${S.perms[id] ? `<small>${why}</small>` : `<small class="todo">${steps(id)}</small>`}</div>${pill(S.perms[id], id)}</li>`).join("")}</ul>`;

function setup() {
  const left = needed().filter(([id]) => !S.perms[id]).length;
  return `<div class="bar" data-drag></div><div class="mid top">${logo("sm")}<h1>${left ? "开好权限，就能上班" : "都开好了"}</h1>
    <p class="st"><span>${left ? `还差 ${left} 项` : S.data?.portrait ? "可以开工了" : "接下来去网页里认识你的助手"}</span></p>${permRows(needed())}
    ${left ? "" : btn("cta", { op: "begin" }, `开始${ic("go")}`)}</div>`;
}

// 后台还在启动，小任务没读出来：先占住三行的位置，读出来了原地换上，按钮不会跳
const WAIT_ROWS = `<div class="th"><b>今日小任务</b><span></span></div><ul class="list sk" aria-hidden="true">${
  "<li><s></s><div><i></i><i></i></div><span class=\"pill\"></span></li>".repeat(3)}</ul>`;

function dayRows() {
  if (!S.data && ["off", "starting", "up"].includes(S.phase)) return WAIT_ROWS;
  const day = S.data?.daily || [];
  if (!day.length) return "";
  const can = S.phase === "up" ? "" : "disabled";
  const end = btn("", { op: "run", id: "daily.swap" }, `${ic("swap", 14)}换一批`, can);
  const rows = day.map((x, i) => {
    const done = x.status === "done";
    const right = done ? '<span class="pill yes">已完成</span>' : x.status === "doing" ? '<span class="pill run">进行中</span>'
      : x.device && S.data.phone?.state !== "ok" ? `<button type="button" class="pill" data-ask="${esc(x.id)}" ${can}>去做</button>`
      : btn("pill", { op: "run", id: "daily.do", args: { index: i + 1 } }, "去做", can);
    return `<li><s class="${done ? "g" : ""}">${ic(x.icon, 18)}</s><div><b title="${esc(x.title)}">${esc(x.title)}</b>
      <small>${done && x.xp ? `修为 +${x.xp}` : esc(x.hint)}</small></div>${right}</li>`;
  }).join("");
  return `<div class="th"><b>今日小任务</b>${end}</div><ul class="list">${rows}</ul>`;
}

const openCta = () => (S.phase === "failed" || S.phase === "gone"
  ? btn("cta", { op: "retry" }, S.phase === "gone" ? "重新启动" : "再试一次")
  : btn("cta", { op: "open", path: "" }, `打开工作台${ic("go")}`, S.phase === "up" ? "" : "disabled"));

const PAGES = {
  home: () => `<div class="mid day">${face(`sm ${run() && !run().waiting ? "busy" : ""}`)}<h1>${esc(name())}</h1>${statusLine()}
    ${S.phase === "failed" ? `<div class="why">${esc(S.error || "")}</div>` : dayRows()}${openCta()}</div>`,
  perms: () => `<div class="mid page"><h2>权限</h2>${permRows(needed())}<h2>用到时再开</h2>${permRows([["files", "folder", "文件访问", "找到聊天软件收到的文件"], ["notify", "bell", "通知", "有事找你时提醒"]])}</div>`,
  general: () => `<div class="mid page"><h2>启动</h2><ul class="list">${sw("desktop_login", "开机自动启动")}${sw("open_browser", "启动后直接打开工作台")}</ul>
    <h2>提醒</h2><ul class="list">${sw("desktop_notify", "做完、要你拿主意时通知我")}${sw("desktop_menubar", "显示常驻图标")}</ul></div>`,
  about: () => {
    const { version = "", update = null } = S.data?.settings || {};
    return `<div class="mid about">${logo()}<h1>赛博打工人</h1><p class="st"><span>只属于你的「贾维斯」</span></p>
      <p class="ver"><span>${version ? `版本 <b>${esc(version)}</b>` : ""}</span>${S.phase !== "up" ? "" : checking ? "<span>正在检查…</span>" : update
        ? btn("", { op: "run", id: "update.install" }, `更新到 ${esc(update.version)}`) : btn("", { op: "run", id: "update.check", tell: true }, "检查更新")}</p></div>`;
  },
};
function sw(key, title) {
  const on = !!(pending[key] ?? S.data?.settings?.[key]);
  return `<li><div><b>${title}</b></div>${btn("sw", { op: "set", key, value: !on },
    "", `role="switch" aria-checked="${on}" aria-label="${title}" ${S.phase === "up" ? "" : "disabled"}`)}</li>`;
}

function card() {
  const r = run();
  const bar = !r || r.waiting ? "" : r.pct == null ? '<div class="pg any"><i></i></div>'
    : `<div class="pg"><i style="width:${Math.max(2, Math.min(100, r.pct))}%"></i></div>`;
  return `<div class="pop"><div class="hero">${face(`xs ${r && !r.waiting ? "busy" : ""}`)}<div><b>${esc(name())}</b>${statusLine()}</div>
    ${r ? `<time>${clock(secOf(r))}</time>` : ""}</div>${bar}${openCta()}
    <div class="foot">${btn("", { op: "stop" }, `${ic("pause", 14)}先停一下`, r ? "" : "disabled")}
    ${btn("", { op: "page", tab: "general" }, `${ic("gear", 14)}设置`)}${btn("", { op: "quit" }, `${ic("power", 14)}退出`)}</div></div>`;
}

// 要手机、平板的小任务：没连上先弹这个，连上了自动开始
const ask = { el: document.getElementById("ask"), task: null, html: "", going: 0 };
const PC = '<rect x="6" y="14" width="74" height="48" rx="6"/><path d="M0 70h86" stroke-width="5"/>';
const PH = '<rect x="164" y="6" width="38" height="66" rx="8"/>';
const LESS = `${PC}<g opacity=".45">${PH}<path d="M80 40h84" stroke-dasharray="4 7"/></g><path d="M43 25v18M35 36l8 8 8-8M33 51h20" class="ok"/>`;
const ART = {
  none: `${PC}${PH}<path d="M80 40h24M140 40h24M104 34v12M140 34v12"/><path d="M111 40h22" class="gap"/>`,
  allow: `${PC}${PH}<path d="M80 40h84"/><rect x="152" y="24" width="62" height="32" rx="7" class="bub"/><text x="183" y="45.500">允许</text>`,
  kit: LESS, go: LESS, bad: LESS,
  ok: `${PC}${PH}<path d="M80 40h84M36 38l5 5 10-10M176 39l5 5 10-10" class="ok"/>`,
};
const HOW = `<ol class="how"><li><i>1</i>用数据线把手机或平板接到电脑</li><li class="tip">第一次连，还要在它上面开一下：</li>
  <li><i>2</i>「关于手机」或「关于平板」里，连点「版本号」7 次</li><li><i>3</i>「开发者选项」里打开「USB 调试」</li></ol>`;
const waitLine = (t) => `<p class="wt"><em></em>${t}</p>`;
function askBody(ph) {  // [标题, 一句说明, 下面的内容]
  const get = (t) => btn("cta", { op: "run", id: "model.download", args: { feature: "mobile" } }, t);
  switch (ph.state) {
    case "kit": return ["还差一个连接组件", "电脑靠它看见、操作手机和平板，只用装一次", get("下载")];
    case "go": return ["正在下载连接组件", `${ph.pct}%`, `<div class="pg"><i style="width:${Math.max(2, ph.pct)}%"></i></div>`];
    case "bad": return ["没下载成", esc(ph.error), get("再试一次")];
    case "allow": return ["在手机或平板上点一下「允许」", "勾上「一律允许」，以后插上就能用", waitLine("点了就自动开始")];
    case "ok": return ["连上了", esc(ph.label), waitLine("这就开始，你歇着")];
    default: return ["先把手机或平板连上电脑", "安卓的都行，苹果的暂时还连不了", HOW + waitLine("正在等它连上，连上就自动开始")];
  }
}
function closeAsk() { clearTimeout(ask.going); ask.going = 0; ask.task = null; renderAsk(); }
function renderAsk() {
  const day = S.data?.daily || [], i = day.findIndex((x) => x.id === ask.task && x.status === "todo");
  if (ask.task && (i < 0 || S.phase !== "up" || S.tab !== "home")) { clearTimeout(ask.going); ask.going = 0; ask.task = null; }
  const ph = S.data?.phone || { state: "none" };
  let html = "";
  if (ask.task) {
    const [title, sub, rest] = askBody(ph);
    html = `<div class="mask"><div class="dlg" role="dialog" aria-modal="true" aria-label="${title}">
      <svg class="art" width="214" height="76" viewBox="-4 0 220 78" aria-hidden="true">${ART[ph.state] || ART.none}</svg>
      <h3>${title}</h3><p class="sub">${sub}</p>${rest}${ph.state === "ok" ? "" : '<button type="button" class="no" data-no>先不做</button>'}</div></div>`;
    if (ph.state !== "ok") { clearTimeout(ask.going); ask.going = 0; }
    else if (!ask.going) ask.going = setTimeout(() => { post({ op: "run", id: "daily.do", args: { index: i + 1 } }); closeAsk(); }, 1400);
  }
  if (html === ask.html) return;
  const was = ask.html;
  ask.html = html;
  ask.el.innerHTML = html;
  ask.el.firstElementChild?.classList.toggle("in", !was);  // 只在刚弹出时有动画，换内容不再闪
}

const app = document.getElementById("app");
let shown = "";
function render() {
  if (!CARD) renderAsk();
  const needSetup = !S.started || !needed().every(([id]) => S.perms[id]);
  const bar = `<div class="bar" data-drag><nav>${TABS.map(([id, t]) => `<button type="button" data-tab="${id}" class="${id === S.tab ? "on" : ""}">${t}</button>`).join("")}</nav></div>`;
  const html = CARD ? card() : needSetup && S.phase !== "up" ? setup() : bar + PAGES[S.tab]();
  if (html === shown) return;
  // 只有计时在走、开关拨了一下：改那几处就好，整页重画会打断转圈和开关滑动的动画
  const live = /<time>[^<]*<\/time>|<button type="button" class="sw"[^>]*>/g;
  if (shown && html.replace(live, "") === shown.replace(live, "") && (html.match(live) || []).length === (shown.match(live) || []).length) {
    const t = document.createElement("template");
    t.innerHTML = html;
    const now = t.content.querySelectorAll("time, .sw");
    app.querySelectorAll("time, .sw").forEach((el, i) => {
      if (el.matches("time")) el.textContent = now[i].textContent;
      else {
        for (const a of now[i].attributes) el.setAttribute(a.name, a.value);
        el.disabled = now[i].disabled;
      }
    });
  } else {
    const keep = document.activeElement?.dataset?.post;
    app.innerHTML = html;
    if (keep) [...app.querySelectorAll("[data-post]")].find((b) => b.dataset.post === keep)?.focus();
  }
  shown = html;
  if (CARD) post({ op: "size", height: Math.ceil(app.firstElementChild.getBoundingClientRect().height) });
}

let hide = 0;
const toastBox = document.getElementById("toast");
function hideIn(ms) {
  clearTimeout(hide);
  hide = setTimeout(() => toastBox.classList.remove("on"), ms);
}
toastBox.addEventListener("mouseenter", () => clearTimeout(hide));
toastBox.addEventListener("mouseleave", () => hideIn(2000));
window.CW = {
  state(s) {
    Object.assign(S, s);
    S.at = Date.now();
    for (const k of Object.keys(pending)) if (S.data?.settings?.[k] === pending[k]) delete pending[k];
    render();
  },
  show(tab) { S.tab = tab; render(); },
  settled(key) { if (key) delete pending[key]; else checking = false; shown = ""; render(); },  // 一个操作有结果了：按钮放开，没改成的开关退回去
  // kind：error 出错了 / info 接下来怎么做 / 空 = 做完了。停留时间和网页的提示（common.js toast）一样，鼠标放上去不消失
  toast(text, kind = "") {
    toastBox.className = `toast on ${kind}`;
    toastBox.innerHTML = `${ic(kind === "error" ? "alert" : kind || "check")}<span>${esc(text)}</span>`;
    hideIn(Math.min(15000, Math.max(kind === "error" ? 6000 : 2600, text.length * 170)));
  },
};
document.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-tab]");
  if (tab) return window.CW.show(tab.dataset.tab);
  if (e.target.closest("[data-no]")) return closeAsk();
  const want = e.target.closest("[data-ask]");
  if (want) { ask.task = want.dataset.ask; return renderAsk(); }
  const b = e.target.closest("[data-post]");
  if (!b || b.disabled) return;
  const msg = JSON.parse(b.dataset.post);
  if (msg.op === "set") { pending[msg.key] = msg.value; render(); }
  if (msg.id === "update.check") { checking = true; render(); }
  if (msg.op === "run") b.disabled = true;  // 下一次状态到了会重画
  post(msg);
});
document.addEventListener("mousedown", (e) => {
  if (e.button === 0 && e.target.closest("[data-drag]") && !e.target.closest("button")) post({ op: "drag" });
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && ask.task) closeAsk(); });
document.addEventListener("contextmenu", (e) => e.preventDefault());
setInterval(() => { if (run()) render(); }, 1000);
render();
post({ op: "ready" });
