// 设置 › 功能组件：一行一个，下载 / 停下 / 删除。settings.js 打开设置时 import 进来，init 给它画页面要用的几样。
const mdl = { list: null, used: 0, timer: 0, was: {}, hold: {}, fresh: new Set() };  // was = 上次的状态，hold = 刚下完满格停一下，fresh = 这次刚下好、还没去用过的
let ctx = null;       // { showing, render, changed, oldServer, body }
let pointAt = "";     // 从别处点「去下载」过来的：滚到那一行亮一下

export const init = (given) => { ctx = given; };
export const point = (feature) => { pointAt = feature; mdl.list = null; };  // 重新读一遍再亮，不会亮到一半被重画掉
export const takeFresh = (feature) => mdl.fresh.delete(feature);  // 是不是刚下好的（问过一次就不算了）
export const started = (feature) => { mdl.was[feature] = "go"; };

export function drawn() {  // 页面画好以后：要指给人看的那一行滚到中间、亮一下
  const row = pointAt && ctx.body().querySelector(`[data-feature="${pointAt}"]`);
  if (!row) return;
  pointAt = "";
  row.scrollIntoView({ block: "center" });
  row.animate([{ background: "var(--accent-soft)" }, { background: "var(--accent-soft)", offset: .6 }, { background: "transparent" }], { duration: 2200 });
}

// 一行一个功能（不写模型名字）：图标 · 名字和一句话 · 大小 · 状态 · 删除 / 停下。
// 下载中不另起一行写进度（会把这一行撑高，开头几秒估的时间也不准）：按钮自己在涨，百分比在鼠标提示里
// 下载按钮和视频页「下载视频」一样：下载时按钮本身从左往右涨满，箭头一直往下掉，下好满格停一下再变「已下载」
const DONE_HOLD = 1200;
const dlFace = (label) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path class="dl-arrow" d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/></svg><span>${label}</span>`;

// 移动设备按连接状态说（ⓘ 下载前就有，先看清怎么连）：接着 = 绿点 + 设备名；插着没授权 = 去设备上点允许；没接 = 原来那句说明 + ⓘ，悬停看怎么连（Android 官方说法）
export function view() {
  if (!mdl.list) return `<p class="muted">正在读取…</p>`;
  const rows = mdl.list.map((f) => {
    const held = mdl.hold[f.id], going = f.state === "go" || held;
    const p = held ? 100 : f.state === "go" && f.total ? (100 * f.got) / f.total : 0;
    const pct = Math.floor(p);
    const sub = f.state === "bad" ? `<span class="ml-eta bad" title="${escapeHtml(f.error)}">${escapeHtml(f.id === "mobile" ? f.error : "下不下来，看看网络再试一次")}</span>`
      : f.state === "no" && f.note ? `<span class="ml-eta">${escapeHtml(f.note)}</span>` : "";
    const doing = f.step ? `${f.step} ${pct}%` : `正在下载 ${pct}%`;
    const cell = f.state === "ok" && !held ? `<span class="ml-st">${icon("check")}<span>已下载</span></span>`
      : `<button type="button" class="btn primary dl-open ml-dl ${going ? "going" : ""}" data-command="model.download" data-args='{"feature":"${f.id}"}' data-model-dl="${f.id}" style="--p:${p.toFixed(1)}%"
          ${going ? "disabled" : ""} title="${going ? escapeHtml(doing) : ""}" aria-label="${going ? escapeHtml(doing) : `下载${f.title}`}">${dlFace(going ? "下载中" : f.state === "bad" ? "重试" : "下载")}<span class="dl-fill" aria-hidden="true">${dlFace("下载中")}</span></button>`;
    const end = f.state === "go" ? `<button type="button" class="icon-btn ml-x" data-command="model.stop" data-args='{"feature":"${f.id}"}' title="停下">${icon("x")}</button>`
      : f.state === "ok" && !held ? `<button type="button" class="icon-btn ml-x row-del" data-command="model.delete" data-args='{"feature":"${f.id}"}' title="删除">${icon("trash")}</button>` : `<span></span>`;
    const desc = f.id === "mobile" ? mobileState(f, f.state === "ok" && !held) : `<small>${escapeHtml(f.text)}</small>`;
    return `<div class="ml-row del-row" data-feature="${f.id}"><span class="ml-ic" aria-hidden="true">${f.icon}</span>
      <div class="ml-main"><b>${escapeHtml(f.title)}</b>${desc}${sub}</div>
      <div class="ml-cols"><span class="ml-size">${fileSize(f.size)}</span>${cell}${end}</div></div>`;
  }).join("");
  return `<div class="set-group ml">
      <p class="muted px-lead">有些功能要先下载才能用，可以在这里下载或删除。</p>
      ${rows}
      ${mdl.used ? `<div class="ml-sum">占用空间 <b>${fileSize(mdl.used)}</b></div>` : ""}
    </div>`;
}

export async function load() {
  clearTimeout(mdl.timer);
  const r = await api("GET", "/api/models").catch(() => null);
  if (!r) return toast(ctx.oldServer, true);
  for (const f of r.features) {  // 刚下完：按钮满格停一下
    if (mdl.was[f.id] === "go" && f.state === "ok") {
      mdl.hold[f.id] = true;
      mdl.fresh.add(f.id);
      setTimeout(() => { delete mdl.hold[f.id]; if (ctx.showing()) ctx.render(); }, DONE_HOLD);
    }
    mdl.was[f.id] = f.state;
  }
  mdl.list = r.features;
  mdl.used = r.used;
  ctx.changed(r.features);
  if (ctx.showing()) {
    ctx.render();
    if (r.features.some((f) => f.state === "go")) mdl.timer = setTimeout(load, 700);  // 下载中：一直刷新进度
  }
}

export async function call(method, url) {
  await api(method, url).catch((e) => toast(e.message || "没做成，再试一次", true));
  load();
}
