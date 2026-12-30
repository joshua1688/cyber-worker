// 应用页：没带 ?app 是应用总览（每个应用一张卡片），带了 ?app=qq 是这个应用的首页（它的工作流一张张卡片）。
// 新建应用、录一个新工作流都交给工作流设计页去做（/?new=1[&app=qq]：点一下目标窗口 → 新建 → 开始录制），这里只展示和跳转
"use strict";

const P = { apps: [], show: "all", q: "" };

const editUrl = (id, extra = "") => `/?workflow=${encodeURIComponent(id)}${extra}`;
const appParam = () => new URLSearchParams(location.search).get("app");

async function load() {
  P.apps = await api("GET", "/api/apps");
  render();
}

function render() {
  const key = appParam();
  const app = P.apps.find((a) => a.platform === key);
  if (key && !app) {
    history.replaceState(null, "", "/apps");
    toast("这个应用已经不在了", true);
  }
  document.title = `${app ? app.title : "应用"} · 赛博打工人`;
  $("#apps-main").innerHTML = `<div class="apps-inner">${app ? appHtml(app) : overviewHtml()}</div>`;
  hydrateIcons($("#apps-main"));
}

// 最近一次运行：时间（今天只写几点几分）、结果
function when(at) {
  const today = new Date().toLocaleDateString("sv-SE");
  return at.slice(0, 10) === today ? at.slice(11, 16) : `${at.slice(5, 10)} ${at.slice(11, 16)}`;
}
function lastHtml(m) {
  if (m.auto?.on) return autoState(m.auto);
  const r = m.last;
  if (!r) return `<span class="run-state none">还没跑过</span>`;
  // 急停、你动了鼠标或键盘：人为停下，工作流没毛病，灰色（和审计页一样），不算成功也不算失败
  const what = r.bad ? "失败" : r.stopped ? "已停下" : r.dry_run ? "空跑通过" : "成功";
  return `<span class="run-state ${r.bad ? "bad" : r.stopped ? "stop" : "ok"}">● ${when(r.at)} ${what}</span>`;
}
// 失败的那一步：「第 2 步：没找到要点的目标」
function failHtml(m) {
  const r = m.last;
  if (!r?.bad) return "";
  const no = /^s(\d+)$/.exec(r.step_id || "");
  // 和审计页、运行面板一样说人话；human 认不出、原样返回的，才去掉括号里的细节
  const raw = (r.detail || "").replace(/^s\d+ /, "");
  const said = human(raw);
  const why = said === raw ? said.split(/[（(]/)[0] : said;
  return `<a class="workflow-fail" href="${editUrl(m.id, r.step_id ? `&step=${encodeURIComponent(r.step_id)}` : "")}">
    ${no ? `第 ${+no[1]} 步：` : ""}${escapeHtml(why || "没做成")} · 去看看 →</a>`;
}

// 开着自动运行的工作流：卡片右上角说它在干什么（等你停手 / 正在读 / 最近一次读到几条新的 / 没读成）
function autoState(a) {
  if (Watching.paused) return `<span class="run-state none">● 已暂停</span>`;
  if (a.state?.blocked) return `<span class="run-state none">● ${escapeHtml(a.state.blocked)}</span>`;
  if (a.state?.wait) return `<span class="run-state none">● 等你停手再读</span>`;
  if (a.state) return `<span class="run-state ok">● 正在读…</span>`;
  const r = a.last;
  if (!r) return `<span class="run-state ok">● 自动运行中</span>`;
  if (!r.ok) return `<span class="run-state bad">● ${when(r.at)} 没读成</span>`;
  return `<span class="run-state ok">● ${when(r.at)} ${r.new ? `新 ${r.new} 条` : "没有新的"}</span>`;
}
const HOW = { signal: "画面变化", every: (a) => `每 ${a.every_minutes} 分钟`, live: "实时" };
function autoBadge(a) {
  const how = typeof HOW[a.when] === "function" ? HOW[a.when](a) : HOW[a.when];
  const n = a.targets.length > 1 ? ` · 盯 ${a.targets.length} 个` : "";
  return `<span class="badge watch" title="在「监控」这一步下面的「自动运行」里改">${icon("eye")}自动 · ${how}${n}${a.on ? "" : "（暂停）"}</span>`;
}

// 全部自动运行的总开关：不只这一个应用的
function watchToggle() {
  const off = Watching.paused;
  return `<button type="button" class="btn sm" data-command="monitor.pause_all" data-args="${escapeHtml(JSON.stringify({ paused: !off }))}"
    title="${off ? "所有应用的自动运行接着盯；第一次只记下现在的内容" : "所有应用的自动运行都先停下"}">${icon(off ? "play" : "pause")}${off ? "继续自动运行" : "全部暂停"}</button>`;
}

// 带放大镜的搜索框
function findBox(id, placeholder, value) {
  return `<label class="find-box">${icon("search")}<input id="${id}" placeholder="${placeholder}" value="${escapeHtml(value)}"
    autocomplete="off" aria-label="${placeholder.replace("…", "")}"></label>`;
}

// ---------------- 应用总览 ----------------

// 搜索和排序一直在（应用多起来时页面不会突然多出一行）；排序默认「最近用过」，记在本机
const SORTS = [["recent", "最近用过"], ["name", "名字"]];
try { P.sort = localStorage.getItem("cw.apps.sort") || "recent"; } catch { P.sort = "recent"; }
P.appQ = "";

// 卡片上的工作流标签：最近跑过的在前，最多 4 个。颜色只为好看，按名字算，同一个工作流不会变色。
const TAG_TONES = ["t1", "t2", "t3", "t4"];
function workflowTags(workflows) {
  if (!workflows.length) return `<span class="app-card-workflows">点进去录第一个工作流</span>`;
  const shown = [...workflows].sort((x, y) => (y.last?.at || "").localeCompare(x.last?.at || "")).slice(0, 4);
  return `<span class="app-card-workflows">${shown.map((m) => `<span class="workflow-tag ${TAG_TONES[hueOf(m.name) % 4]}" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}</span>`).join("")}${
    workflows.length > 4 ? `<span class="workflow-tag more">+${workflows.length - 4}</span>` : ""}</span>`;
}

// 应用的大头像：鼠标放上去能换图标
function appAvatar(a) {
  return `<span class="avatar-wrap">${avatar(a.platform, "lg", a.title)}<span class="avatar-edit" role="button" tabindex="0" data-ui="input" data-icon-for="${escapeHtml(a.platform)}" title="换一张图片当图标">换图标</span></span>`;
}

// 换图标：卡片本身是链接，这里抢在跳转之前
let iconFor = null;
const iconFile = Object.assign(document.createElement("input"), { type: "file", accept: "image/png,image/jpeg,image/webp", hidden: true });
document.body.append(iconFile);
function pickIcon(e) {
  const btn = e.target.closest?.("[data-icon-for]");
  if (!btn) return;
  e.preventDefault();
  e.stopPropagation();
  iconFor = btn.dataset.iconFor;
  iconFile.click();
}
document.addEventListener("click", pickIcon, true);
document.addEventListener("keydown", (e) => { if (e.key === "Enter") pickIcon(e); }, true);
iconFile.addEventListener("change", async () => {
  const file = iconFile.files[0];
  iconFile.value = "";
  if (!file) return;
  const res = await fetch(`/api/app-icon/${encodeURIComponent(iconFor)}`, { method: "PUT", body: file }).catch(() => null);
  if (!res?.ok) { toast((await res?.json().catch(() => null))?.detail || "图标没换成：工作室连不上了", true); return; }
  toast("图标换好了");
  P.apps = await api("GET", "/api/apps");
  render();
  refreshIcons();
});
// 图片地址没变，要让浏览器重新取一次
function refreshIcons() {
  for (const img of document.querySelectorAll(".app-icon")) img.src = `${img.src.split("?")[0]}?v=${Date.now()}`;
}

// 项目自带的应用固定排最前（pinned 1、2…），你自己的应用在后面再按选的方式排
const pinOrder = (a) => a.pinned || Infinity;

function overviewHtml() {
  const q = P.appQ.trim().toLowerCase();
  const apps = P.apps
    .filter((a) => !q || a.title.toLowerCase().includes(q) || a.workflows.some((m) => m.name.toLowerCase().includes(q)))
    .sort((x, y) => pinOrder(x) - pinOrder(y) || (P.sort === "name" ? x.title.localeCompare(y.title, "zh")
      : (y.last_at || "").localeCompare(x.last_at || "") || x.title.localeCompare(y.title, "zh")));
  const total = P.apps.reduce((n, a) => n + a.workflows.length, 0);
  const cards = apps.map((a) => {
    const t = a.today;
    return `<a class="app-card" href="/apps?app=${encodeURIComponent(a.platform)}">
      <span class="app-card-head">${appAvatar(a)}<span><b>${escapeHtml(a.title)}</b>
        <small>${a.workflows.length ? `${a.workflows.length} 个工作流` : "还没有工作流"}</small></span></span>
      ${workflowTags(a.workflows)}
      <span class="app-card-foot">${!t.runs ? `<span class="muted">今天还没运行</span>`
        : `<span class="muted">今天 ${t.runs} 次</span>${t.bad ? `<span class="bad-text">${t.bad} 次失败</span>` : `<span class="ok-text">全部成功</span>`}`}</span>
    </a>`;
  }).join("");
  return `
    <div class="apps-head">
      <div><h1>应用</h1><p class="muted">${P.apps.length ? `${P.apps.length} 个应用 · ${total} 个工作流`
        : "一个应用就是一个软件或网站（QQ、微信、B站…），里面放它的各种工作流。点下面的「新建应用」开始"}</p></div>
      <span class="grow"></span>
      <button class="btn" data-ui="input" data-act="import">${icon("upload")}导入应用包</button>
    </div>
    ${P.apps.length ? `<div class="apps-tools">
      ${findBox("apps-find", "搜索应用或工作流…", P.appQ)}
      <span class="grow"></span>
      <span class="muted small">排序</span>
      <div class="seg" role="radiogroup" aria-label="排序">${SORTS.map(([k, label]) =>
        `<button type="button" data-ui="nav" data-sort="${k}" class="${P.sort === k ? "on" : ""}">${label}</button>`).join("")}</div>
    </div>` : ""}
    <div id="apps-results">
    <div class="app-grid">
      ${cards}
      <a class="app-card app-new" href="/?new=1" title="点一下要自动化的程序窗口，名字和尺寸自动识别，接着开始录第一个工作流">
        <span class="app-new-ico">${icon("plus")}</span>
        <b>新建应用</b>
      </a>
    </div>
    ${q && !apps.length ? `<p class="muted center">没有找到「${escapeHtml(P.appQ)}」</p>` : ""}
    </div>
    <p class="muted small center">也可以把 .cwpack 文件直接拖进这个页面</p>`;
}

// ---------------- 应用首页 ----------------

const FILTERS = [["all", "全部"], ["auto", "自动运行"], ["bad", "失败"], ["new", "没跑过"]];
const keep = { all: () => true, auto: (m) => m.auto?.on, bad: (m) => m.last?.bad || m.auto?.status === "error",
  new: (m) => !m.last && !m.auto?.last };
function appHtml(a) {
  const q = P.q.trim().toLowerCase();
  const shown = a.workflows.filter(keep[P.show])
    .filter((m) => !q || m.name.toLowerCase().includes(q) || m.description.toLowerCase().includes(q));
  const t = a.today;
  const cards = shown.map((m) => `
    <article class="workflow-card ${m.last?.bad ? "bad" : ""} ${m.auto?.on ? "auto" : ""}" data-open="${editUrl(m.id)}">
      <div class="workflow-main">
        <span class="workflow-title">
          <a class="workflow-name" href="${editUrl(m.id)}">${escapeHtml(m.name)}</a>
          <button type="button" class="pencil" data-ui="input" data-edit="name" data-id="${escapeHtml(m.id)}" title="改名" aria-label="给「${escapeHtml(m.name)}」改名">${icon("pencil")}</button>
          <span class="grow"></span>${lastHtml(m)}
        </span>
        <span class="workflow-desc-row">${m.description
          ? `<span class="workflow-desc" title="${escapeHtml(m.description)}">${escapeHtml(m.description)}</span>
             <button type="button" class="pencil" data-ui="input" data-edit="description" data-id="${escapeHtml(m.id)}" title="改说明" aria-label="编辑「${escapeHtml(m.name)}」的说明">${icon("pencil")}</button>`
          : m.auto?.latest ? `<span class="workflow-desc muted" title="${escapeHtml(m.auto.latest)}">最新：${escapeHtml(m.auto.latest)}</span>`
          : `<button type="button" class="add-desc" data-ui="input" data-edit="description" data-id="${escapeHtml(m.id)}">＋ 加一句说明</button>`}</span>
        <span class="workflow-meta">${m.steps} 步 · 约 ${Math.round(m.seconds)} 秒${m.auto ? autoBadge(m.auto) : ""}${m.sends ? `<span class="badge send" title="这个工作流会把东西发出去">会发送</span>` : ""}</span>
      </div>
      ${failHtml(m)}
      <span class="workflow-actions">
        <a class="btn sm" href="${editUrl(m.id)}">${icon("edit")}编辑</a>
        <a class="btn sm" href="${editUrl(m.id, "&dry=1")}" title="打开这个工作流，完整走一遍但不发送">${icon("flask")}空跑</a>
      </span>
    </article>`).join("");
  const autos = a.workflows.filter(keep.auto).length;
  return `
    <nav class="crumbs" aria-label="位置"><a href="/apps">应用</a><span>›</span><b>${escapeHtml(a.title)}</b></nav>
    <div class="apps-head">
      ${appAvatar(a)}
      <div><h1>${escapeHtml(a.title)}</h1><p class="muted">${
        `${a.workflows.length} 个工作流${autos ? ` · ${autos} 个在自动运行` : ""} · ${t.runs ? `今天运行 ${t.runs} 次${t.bad ? `，${t.bad} 次失败` : "，全部成功"}` : "今天还没运行"}`}</p></div>
      <span class="grow"></span>
      <a class="btn primary" data-tour-record href="/?new=1&app=${encodeURIComponent(a.platform)}"><span class="rec-dot"></span>录一个新工作流</a>
      <span class="more-group">
        <button class="btn" data-ui="toggle" data-act="more" aria-label="更多操作" aria-haspopup="menu" title="更多操作">${icon("more")}</button>
        <span class="menu app-menu" role="menu" hidden>
          ${a.workflows.length ? `<button type="button" class="ctx-item" data-command="app.export" data-args="${escapeHtml(JSON.stringify({ app: a.platform }))}" role="menuitem" title="把这个应用的全部工作流打成一个 .cwpack 文件，发给别人拖进页面就能用">${
            icon("download")}<span>导出应用包</span></button>
          <div class="menu-sep"></div>` : ""}
          ${a.icon_custom ? `<button type="button" class="ctx-item" data-command="app.reset_icon" data-args="${escapeHtml(JSON.stringify({ app: a.platform }))}" role="menuitem">${icon("image")}<span>恢复默认图标</span></button>
          <div class="menu-sep"></div>` : ""}
          <button type="button" class="ctx-item danger" data-command="app.delete" data-args="${escapeHtml(JSON.stringify({ app: a.platform }))}"
            role="menuitem">${icon("trash")}<span>删除这个应用</span></button>
        </span>
      </span>
    </div>
    ${a.workflows.length ? `
    <div class="apps-tools">
      <div class="seg" role="tablist" aria-label="筛选">${FILTERS.map(([k, label]) => {
        const n = a.workflows.filter(keep[k]).length;
        return `<button type="button" data-ui="nav" data-show="${k}" class="${P.show === k ? "on" : ""}">${label} ${n}</button>`;
      }).join("")}</div>
      ${autos ? watchToggle() : ""}
      <span class="grow"></span>
      ${findBox("apps-q", "搜索工作流…", P.q)}
    </div>
    <div id="apps-results">${shown.length ? `<div class="workflow-grid">${cards}</div>` : `<p class="muted">没有符合条件的工作流</p>`}</div>`
    : `<div class="empty"><div class="empty-ico">${icon("workflow", "lg")}</div><h3>还没有工作流</h3>
       <p>点右上角「录一个新工作流」，再去 ${escapeHtml(a.title)} 里像平时一样操作一遍就行。</p></div>`}`;
}

// ---------------- 交互 ----------------

$("#apps-main").addEventListener("click", async (e) => {
  const pencil = e.target.closest("[data-edit]");
  if (pencil) {
    startInlineEdit(pencil);
    return;
  }
  // 点卡片上别的地方（不是按钮、链接、输入框）：进编辑器
  const card = e.target.closest("[data-open]");
  if (card && !e.target.closest("a, button, input")) {
    location.href = card.dataset.open;
    return;
  }
  const sort = e.target.closest("[data-sort]");
  if (sort) {
    P.sort = sort.dataset.sort;
    try { localStorage.setItem("cw.apps.sort", P.sort); } catch {}
    render();
    return;
  }
  const show = e.target.closest("[data-show]");
  if (show) {
    P.show = show.dataset.show;
    render();
    return;
  }
  const cmd = e.target.closest("[data-command]");
  if (cmd) {  // 命令由 Commands 做；要点两次的（删除）第一次点了菜单留着
    if (!cmd.dataset.confirm || cmd.dataset.armed) $(".app-menu")?.setAttribute("hidden", "");
    return;
  }
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "import") $("#pack-file").click();
  else if (act === "more") $(".app-menu").hidden = !$(".app-menu").hidden;
});
// 搜索：只换下面的结果，搜索框本身不动（换掉它的话，中文输入法正在打的拼音就断了，中文根本打不进去）；
// 打拼音的过程中不筛，选好字再筛

function search(input) {
  if (input.id === "apps-q") P.q = input.value;
  else P.appQ = input.value;
  const app = P.apps.find((a) => a.platform === appParam());
  const box = document.createElement("div");
  box.innerHTML = app ? appHtml(app) : overviewHtml();
  $("#apps-results").innerHTML = box.querySelector("#apps-results").innerHTML;
  hydrateIcons($("#apps-results"));
}
$("#apps-main").addEventListener("input", (e) => {
  if ((e.target.id === "apps-q" || e.target.id === "apps-find") && !e.isComposing) search(e.target);
});
$("#apps-main").addEventListener("compositionend", (e) => {
  if (e.target.id === "apps-q" || e.target.id === "apps-find") search(e.target);
});

// 卡片上原地改名 / 写说明：Enter 或点别处保存，Esc 取消；名字空着不改
function startInlineEdit(pencil) {
  const field = pencil.dataset.edit;
  const id = pencil.dataset.id;
  const m = P.apps.flatMap((a) => a.workflows).find((x) => x.id === id);
  if (!m) return;
  // 没有说明时点的是「＋ 加一句说明」本身：就地换成输入框
  const shown = pencil.parentElement.querySelector(field === "name" ? ".workflow-name" : ".workflow-desc") || pencil;
  const input = document.createElement("input");
  input.className = `input inline-edit ${field}`;
  input.value = m[field];
  input.placeholder = field === "name" ? "工作流名" : "一句话说它是做什么的，比如：在群里发一条消息";
  shown.replaceWith(input);
  pencil.hidden = true;
  input.focus();
  input.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const value = input.value.trim();
    if (!save || value === m[field] || (field === "name" && !value)) return render();
    const r = await attempt(() => api("PATCH", `/api/workflows/${id}/meta`, { [field]: value }));
    if (r) {
      Object.assign(m, r);
      if (field === "name" && r.name !== value) toast(`同一个应用里已经有「${value}」了，改成了「${r.name}」`);
    }
    render();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") finish(true);
    else if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));  // 点别处 = 保存（全站规矩：回车、点外面都算数，Esc 才是不改）
}

// 点菜单外面就关掉。用点击那一刻的路径判断：第一次点「删除」时按钮的内容会被换成「确认删除…」，
// 被点中的那个元素已经不在页面上了，用 e.target.closest 会以为点在了外面、把菜单关掉，第二下就点不到了
document.addEventListener("click", (e) => {
  if (clickedOutside(e, ".more-group")) $(".app-menu")?.setAttribute("hidden", "");
});

// 删除整个应用（按钮点两次才删，第一次按钮变红写明删什么）：删了挪进回收站，回到总览时能撤销
Commands.on("app.delete", async (args, el) => {
  const r = await Commands.call("app.delete", args);
  if (el) location.href = `/apps?undo=${encodeURIComponent(r.data.trash)}&name=${encodeURIComponent(r.data.title)}`;
  else attempt(load);
  return r.say;
});
Commands.on("app.reset_icon", async (args) => {
  const say = await Commands.server("app.reset_icon", args);
  P.apps = await api("GET", "/api/apps");
  render();
  refreshIcons();
  return say;
});

// 刚删了一个应用：提示一下，能撤销（不会自己消失太快：12 秒）
function undoNotice(trash, name) {
  const el = document.createElement("div");
  el.className = "toast";
  el.innerHTML = `${icon("trash")}<span>已删除「${escapeHtml(name)}」</span><button type="button" class="btn sm" data-command="app.restore">撤销</button>`;
  el.querySelector("button").dataset.args = JSON.stringify({ trash });
  el.querySelector("button").addEventListener("click", () => el.remove());
  toastBox().append(el);
  setTimeout(() => el.remove(), 12000);
}

async function importPack(file) {
  const r = await attempt(() => api("POST", "/api/packs", file));
  if (!r) return;
  toast(`已导入「${r.title || r.platform}」：${r.ids.length} 个工作流`);
  history.replaceState(null, "", `/apps?app=${encodeURIComponent(r.platform)}`);
  await attempt(load);
}
$("#pack-file").addEventListener("change", (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (file) importPack(file);
});
dropPacks(importPack);

// 有新的运行结果（编辑页在跑工作流）：卡片上的「最近一次」跟着更新
connectEvents((ev) => {
  if (ev.type === "settings") Settings.applyRemote(ev);
  if (ev.type === "run_state" && ev.state === "done") attempt(load);
  if (ev.type === "monitor_run") attempt(load);
  if (ev.type === "apps") attempt(load);  // 助手改了工作流名、说明，删了工作流或应用
  // 卡片上的「等你停手再读 / 正在读」：只在换了一种状态时刷新（倒计时每秒都推，不跟着刷）
  if (ev.type === "monitor_state") {
    const kind = ev.state ? (ev.state.blocked || (ev.state.wait ? "wait" : "busy")) : "";
    if (monitorKinds[ev.key] !== kind) {
      monitorKinds[ev.key] = kind;
      attempt(load);
    }
  }
});
const monitorKinds = {};

function startTour() {
  Tour.start([
    { el: "#apps-main", title: "应用和工作流",
      body: "一个应用就是一个软件或网站，比如 QQ。点进一个应用，能看到它的各种工作流（刷动态、群聊天…）：每个工作流是做什么的、最近一次跑得怎么样，点卡片就进去编辑。" },
    { el: ".app-new", title: "新建应用",
      body: "点这张卡片，再去点一下要自动化的程序窗口，就会建好应用并开始录第一个工作流。" },
    { el: "[data-tour-record]", title: "录一个新工作流",
      body: "点这里，再去那个软件里像平时一样操作一遍，就录成一个工作流。导出、删除应用在旁边的 ⋯ 里。" },
  ], "cw.tour.apps", () => dispatchEvent(new Event("cw:tour-end")));  // 引导时助手不说话，看完再打招呼
}
Commands.on("page.tour", () => { startTour(); return ""; });

(async () => {
  const q = new URLSearchParams(location.search);
  if (q.get("undo")) {
    undoNotice(q.get("undo"), q.get("name") || "应用");
    history.replaceState(null, "", "/apps");
  }
  if (q.has("deleted")) {  // 在编辑器里删了一个工作流：回到这里提示，能撤销
    undoToast({ undo: q.get("deleted") }, "已删除");
    history.replaceState(null, "", q.get("app") ? `/apps?app=${encodeURIComponent(q.get("app"))}` : "/apps");
  }
  await attempt(load);
})();
Commands.on("app.restore", async (args) => {
  const r = await Commands.call("app.restore", args);
  toast("放回来了");
  history.replaceState(null, "", `/apps?app=${encodeURIComponent(r.data.platform)}`);
  await attempt(load);
  return "";
});
// 暂停 / 继续了：开关和卡片跟着变；正在改名、打字时先不动
document.addEventListener("watch-change", () => {
  if (P.apps?.length && !document.activeElement?.matches("#apps-main input, #apps-main textarea")) render();
});
