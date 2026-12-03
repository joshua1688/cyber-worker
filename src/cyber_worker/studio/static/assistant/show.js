// 助手窗：下载的文件、挑视频、找到的片段、show 卡片、图片查看器
import { late } from "./late.js";
import {
  HIT_ROWS,
  S,
  active,
  el,
  esc,
} from "./shell.js";
import {
  cardHtml,
} from "./task.js";
import {
  briefUrl,
  clockOf,
  shotSaid,
} from "./cards.js";

// 前面的部分在调用时才用到的名字：一开始就挂到 late 上（函数声明会提升，和拆之前一样；读到的是活的值）
Object.defineProperties(late, {
  fileRows: { get: () => fileRows, enumerable: true },
  filesCard: { get: () => filesCard, enumerable: true },
  momentsCard: { get: () => momentsCard, enumerable: true },
  pickCard: { get: () => pickCard, enumerable: true },
  showCard: { get: () => showCard, enumerable: true },
  viewImages: { get: () => viewImages, enumerable: true },
});

// ---------------- 下载的文件（浏览器下的文件 + 助手下的视频，一行一个） ----------------
// 在下的那一行整行就是进度条（灰底 = 全部，淡绿 = 已经下好的）；下好了：打开、在文件夹中显示；没下成：红字原因 + 再试一次
const sizeText = (n) => n >= 1 << 30 ? `${(n / (1 << 30)).toFixed(1)} GB` : n >= 1 << 20 ? `${(n / (1 << 20)).toFixed(1)} MB`
  : n >= 1024 ? `${Math.round(n / 1024)} KB` : n > 0 ? `${n} B` : "";
const FILE_POLL_MS = 1000;
// 卡片上放哪几行：助手下的视频（v-）不放，进度在那一步上，详细的在视频页「下载视频」按钮的弹窗里
const fileRows = (c) => (c.items || []).filter((r) => !String(r.id).startsWith("v-"));
function filesCard(c) {
  const n = el(`<div class="assist-files"></div>`);
  let rows = fileRows(c).map((r) => ({ ...r }));
  const pct = (r) => r.size > 0 ? Math.min(100, Math.floor(r.got * 100 / r.size)) : 0;
  const sub = (r) => {
    if (r.status === "going") {
      const part = r.size > 0 ? `${sizeText(r.got)} / ${sizeText(r.size)}` : sizeText(r.got) || "开始下载";
      return `${r.size > 0 ? `<b>${pct(r)}%</b> · ` : ""}${esc(part)}`;
    }
    if (r.status === "failed") return `<span class="bad">没下成：${esc(r.error || "下载没成功")}</span>`;
    if (r.status === "stopped") return "已停下";
    return esc([sizeText(r.size), r.site].filter(Boolean).join(" · "));
  };
  // 视频用视频页的播放器（只是看）；别的文件走命令 file.*
  const fa = (id, r) => `data-args="${esc(JSON.stringify({ id: r.id }))}" data-command="${id}"`;
  const acts = (r) => r.status === "done" ? `${r.kind === "video" && r.play ? `<button type="button" data-ui="view" data-f="open" title="打开">${icon("play")}</button>`
    : `<button type="button" data-command="file.open" ${fa("file.open", r)} title="打开">${icon(r.kind === "video" ? "play" : "page")}</button>`}
      <button type="button" data-command="file.reveal" ${fa("file.reveal", r)} title="在文件夹中显示">${icon("folder")}</button>`
    : r.status === "going" ? `<button type="button" data-command="file.stop" ${fa("file.stop", r)} title="停下">${icon("x")}</button>`
      : `<button type="button" data-command="file.retry" ${fa("file.retry", r)} title="再试一次">${icon("refresh")}</button>`;
  const draw = () => {
    // 视频在视频库里（不在「下载」文件夹）：全是视频就带去视频页；有别的文件才打开「下载」文件夹
    const onlyVideos = rows.length > 0 && rows.every((r) => r.kind === "video");  // 浏览器下的视频也进视频库
    const where = onlyVideos ? `<a href="/videos?tab=dl" data-f="videos">去视频页看</a>` : `<a href="#" data-f="folder">打开「下载」文件夹</a>`;
    n.innerHTML = `<h5>${icon("download")}下载的文件${where}</h5>${rows.map((r) => `
      <div class="fr ${esc(r.status)}" data-id="${esc(r.id)}" style="--p:${pct(r)}%">
        <span class="ft ${esc(r.kind)}">${esc(r.ext || "")}</span>
        <div class="fm"><div class="fn" title="${esc(r.name)}">${esc(r.name)}</div><div class="fs">${sub(r)}</div></div>
        <span class="fa">${acts(r)}</span></div>`).join("")}`;
  };
  const post = async (url) => {
    const r = await fetch(url, { method: "POST" });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "没做成");
    return r.json();
  };
  // 任务结束以后还在下的（再试一次的）：自己问进度，直到下完
  let polling = false;
  const follow = async () => {
    if (polling) return;
    polling = true;
    while (rows.some((r) => r.status === "going") && n.isConnected) {
      await new Promise((ok) => setTimeout(ok, FILE_POLL_MS));
      for (const r of rows.filter((x) => x.status === "going")) {
        const got = await fetch(`/api/files/${encodeURIComponent(r.id)}`).then((x) => x.ok ? x.json() : null).catch(() => null);
        if (got) Object.assign(r, got); else r.status = "stopped";  // 问不到了（工作室重启过）：不再转
      }
      draw();
    }
    polling = false;
  };
  n.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-f]");
    if (!b) return;
    e.preventDefault();
    const r = rows.find((x) => x.id === b.closest("[data-id]")?.dataset.id);
    try {
      if (b.dataset.f === "videos") location.href = "/videos?tab=dl";  // 下的视频在「下载的视频」标签
      else if (b.dataset.f === "folder") await post("/api/files/folder");
      else if (b.dataset.f === "open" && r?.play) playAt(r.play, 0);
    } catch (err) {
      b.disabled = false;
      toast(err.message || String(err), true);
    }
  });
  n.addEventListener("cw:command", (e) => {  // 再试一次：换成新的那一行（编号变了），接着问进度
    if (e.detail.id !== "file.retry" || !e.detail.data) return;
    const r = rows.find((x) => x.id === e.target.closest("[data-id]")?.dataset.id);
    if (r) { Object.assign(r, e.detail.data); draw(); follow(); }
  });
  n.update = (fresh) => {  // 任务还在做：后台给的是最新的
    const mine = new Map(rows.map((r) => [r.id, r]));
    rows = fileRows(fresh).map((r) => ({ ...(mine.get(r.id) || {}), ...r }));
    draw();
  };
  draw();
  if (rows.some((r) => r.status === "going") && !active(S.run?.data)) follow();
  return n;
}
// 网页里找到好几个视频：勾选要下的（同视频页的下载弹窗），下载选中的交给同一个下载队列
// 挑好了（或回看旧任务）：卡片收成普通的一问一答，和别的选择题一样
function pickCard(c, done) {
  const asked = () => { const q = el(`<div class="assist-result bub"></div>`); q.textContent = PickList.asked(c); return q; };
  if (done) return asked();
  const n = el(`<div class="assist-result pk-card"></div>`);
  let sel = PickList.all(c), sending = false;
  const draw = () => { n.innerHTML = PickList.html(c, sel); };
  n.addEventListener("click", async (e) => {
    if (sending) return;
    const got = PickList.click(e, c, sel);
    if (got === "go") {
      sending = true;
      try { await PickList.send(c.id, c, sel); } catch (err) { sending = false; toast(err.message, true); return; }
      const you = el(`<div class="assist-you"></div>`);
      you.textContent = PickList.answer(c, sel);
      n.replaceWith(asked(), you);
      return;
    }
    if (got) { sel = got; draw(); }
  });
  draw();
  return n;
}
// 在视频里找到的片段：每处一张分镜图（序号、时间角标同网格图）+ 时间段 + 画面里发生了什么 + 这段说的话；点图打开查看器
function momentsCard(c) {
  const n = el(`<div class="assist-result va"></div>`);
  const tile = (h, k) => `<button type="button" class="va-pic" data-ui="view" data-hit="${k}" title="${clockOf(h.start || 0)}–${clockOf(h.end || h.start || 0)}"><img src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>`;
  // 找到的多（数几次、都找出来）：像网格图那样一格一格全排出来，点一格看那个镜头；少的照旧一处一行
  const many = c.hits.length > HIT_ROWS;
  n.innerHTML = `<div class="va-h">找到的片段<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span><span class="va-num">· ${c.total != null && c.total > c.hits.length ? `${c.hits.length} / 共 ${c.total} 处` : `${c.hits.length} 处`}</span></small></div>
    ${many ? `<div class="va-hits">${c.hits.filter((h) => h.image).map((h) => tile(h, c.hits.indexOf(h))).join("")}</div>` : ""}
    ${(many ? [] : c.hits).map((h, k) => `<div class="va-hit">
      ${h.image ? `<button type="button" class="va-pic" data-ui="view" data-hit="${k}"><img src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>` : ""}
      <div class="va-hit-t"><b>${clockOf(h.start || 0)}–${clockOf(h.end || h.start || 0)}</b>${h.what ? ` ${esc(h.what)}` : ""}</div>
      ${h.said ? `<div class="va-hit-said">「${esc(h.said)}」</div>` : ""}</div>`).join("")}`;
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-hit]");
    if (!b) return;
    const want = c.hits[Number(b.dataset.hit)].n;
    const at = (c.shots || []).filter((r) => r.image && !r.repeat).findIndex((r) => r.n === want);
    viewImages(c, "one", Math.max(0, at));
  });
  return n;
}
// 把找到的东西给你看（模型用 show 挑的方式）：拼图按出场分段 / 列表左图右字（没图就只有文字）/ 表格 / 一两张大图。
// 图都是分析过的视频里的镜头：点一张打开大图查看器，前后翻得到
function showCard(c) {
  const n = el(`<div class="assist-result va sh sh-${esc(c.view)}"></div>`);
  // 缺画面（这一集没有、这一行没图）放空图，和真图一样大小
  const none = (label) => `<span class="va-pic no-pic">${emptyPic(label)}</span>`;
  const pic = (h, cls = "va-pic") => h?.image ? `<button type="button" class="${cls}" data-ui="view" data-n="${esc(h.n)}" data-set="${esc(h.set ?? "")}"><img src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>` : "";
  const count = (c.groups || []).reduce((k, g) => k + g.items.length, 0);  // 几个视频放在一张卡片里：title 是「N 个视频」
  const head = c.title ? `<div class="va-h">${esc(c.heading || "找到的片段")}<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span>${count ? `<span class="va-num">· ${count} 处</span>` : ""}</small></div>`
    : c.heading ? `<div class="va-h">${esc(c.heading)}</div>` : "";
  let body = "";
  if (c.view === "grid") {
    body = (c.groups || []).map((g) => `<div class="sh-seg">${g.title || g.note ? `<div class="sh-seg-h"><b>${esc(g.title)}</b><small>${g.items.length ? `${g.items.length} 个镜头` : "没有"}${g.note ? ` · ${esc(g.note)}` : ""}</small></div>` : ""}
      <div class="sh-strip">${g.items.length ? g.items.map((h) => pic(h)).join("") : none()}</div></div>`).join("");
  } else if (c.view === "list") {
    const imgs = (c.rows || []).some((r) => r.image || r.cover);
    const cover = (r) => r.cover ? `<span class="va-pic"><img src="/api/videos/thumb/${r.cover.split("/").map(encodeURIComponent).join("/")}" alt="" loading="lazy">${
      r.length ? `<span class="va-tm">${esc(r.length)}</span>` : ""}</span>` : "";
    // 视频时长：有封面就标在图右下角（同视频页），没图才跟在名字后面
    const len = (r) => r.length && !r.cover ? ` <span class="sh-len">${esc(r.length)}</span>` : "";
    // 上面标题、下面说明；镜头图右下角已经标了开始时间，时间只是那个时就不再写一遍
    const tm = (r) => r.time && !(r.image && r.time.trim() === clockOf(r.start || 0)) ? r.time : "";
    // 带网址的一行：标题是字，下面一行小字是网址本身，只有它能点（新标签页打开）；没有标题就只放这行网址
    const url = (r) => r.url ? `<a class="sh-url" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${esc(r.url)}</a>` : "";
    const words = (r) => `${r.title ? `<b class="sh-tt">${esc(r.title)}</b>` : ""}${url(r)}${tm(r) ? `<b>${esc(tm(r))}</b>` : ""}${r.text || len(r) ? `<p>${esc(r.text || "")}${len(r)}</p>` : ""}${r.small ? `<small>${esc(r.small)}</small>` : ""}`;
    // 怎么排是模型挑的（layout）：大图卡片 / 表格 / 一行一条（没写就一行一条）
    const rs = c.rows || [];
    const col = (k) => rs.some((r) => r[k]);
    body = c.layout === "cards" ? `<div class="sh-cards">${rs.map((r) => `<div>${pic(r) || cover(r) || (imgs ? none() : "")}${words(r)}</div>`).join("")}</div>`
      : c.layout === "table" ? `<div class="sh-tw"><table class="sh-table">${rs.map((r) => `<tr>${imgs ? `<td class="pic">${pic(r) || cover(r) || none()}</td>` : ""}${
        col("title") ? `<td class="first">${esc(r.title || "")}</td>` : ""}${col("url") ? `<td>${url(r)}</td>` : ""}${
        col("time") ? `<td${col("title") ? "" : ' class="first"'}>${esc(r.time || "")}</td>` : ""}${col("text") ? `<td${col("time") || col("title") ? "" : ' class="first"'}>${esc(r.text || "")}</td>` : ""}${
        col("small") ? `<td>${esc(r.small || "")}</td>` : ""}${col("length") && !imgs ? `<td class="n">${esc(r.length || "")}</td>` : ""}</tr>`).join("")}</table></div>`
      : `<div class="sh-list ${imgs ? "" : "plain"}">${(c.rows || []).map((r) => `<div class="sh-row">${imgs ? pic(r) || cover(r) || none() : ""}
      <div>${words(r)}</div></div>`).join("")}</div>`;
  } else if (c.view === "table") {
    body = `<div class="sh-tw"><table class="sh-table">${c.columns?.length ? `<tr>${c.columns.map((x) => `<th>${esc(x)}</th>`).join("")}</tr>` : ""}
      ${(c.cells || []).map((row) => `<tr>${row.map((x, i) => `<td${i === 0 ? ' class="first"' : ""}>${esc(x)}</td>`).join("")}</tr>`).join("")}</table></div>`;
  } else if (c.view === "image") {
    const two = (c.images || []).length > 1;
    body = `<div class="sh-big ${two ? "two" : ""}">${(c.images || []).map((h) => `<figure>${pic(h)}${h.caption ? `<figcaption>${esc(h.caption)}</figcaption>` : ""}</figure>`).join("")}</div>`;
  }
  n.innerHTML = head + body;
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-n]");
    if (!b) return;
    const v = c.sets?.[b.dataset.set] ? { ...c, ...c.sets[b.dataset.set] } : c;  // 这个镜头是哪个视频的
    const at = (v.shots || []).filter((r) => r.image && !r.repeat).findIndex((r) => String(r.n) === b.dataset.n);
    viewImages(v, "one", Math.max(0, at));
  });
  return n;
}
// 图片查看器右上角 ⋯ 里的操作：跟着看的是什么变（单个分镜 / 网格图），图来自哪个视频文件夹（folder）才有播放、设封面。
// 叫法按两个平台通用的写：在文件夹中显示（访达 / 资源管理器）、用默认程序打开（预览 / 照片）
const COPY_KEY = IS_MAC ? "⌘C" : "Ctrl+C";
function viewerItems(c, mode, r) {
  const said = (c.shots || []).filter((x) => x.text);
  const items = mode === "one" ? [
    c.folder && ["play", "play", "从这里开始播放"], null,
    ["copy-img", "copy", "复制图片", COPY_KEY], r.text && ["copy-text", "page", "复制这段话"], null,
    c.folder && ["cover", "image", "设为视频封面", "", { file: r.image }], ["save", "download", "存到下载文件夹"], null,
    ["open", "window", "用默认程序打开"], ["reveal", "folder", "在文件夹中显示"],
  ] : [
    said.length && ["copy-all", "page", "复制全部文字稿"], c.grids?.length && ["save-grids", "download", c.grids.length > 1 ? `存 ${c.grids.length} 张网格图到下载文件夹` : "存网格图到下载文件夹"], null,
    (c.grids?.length || c.folder) && ["reveal-grid", "folder", "在文件夹中显示"],
  ];
  // 去掉没有的项、开头结尾和连着的分隔线
  const out = items.filter((x) => x !== false && x !== undefined && x !== "" && x !== 0);
  return out.filter((x, k) => x || (k > 0 && k < out.length - 1 && out[k - 1]));
}
const viewerMenu = (items) => `<div class="va-lb-menu" role="menu">${items.map((x) => x
  ? `<button type="button" role="menuitem" ${x[4] ? `data-command="video.${x[0]}" data-args="${esc(JSON.stringify(x[4]))}" data-toast` : `data-ui="view" data-act="${x[0]}"`}>${icon(x[1])}<span>${x[2]}</span>${x[3] ? `<kbd>${x[3]}</kbd>` : ""}</button>`
  : "<hr>").join("")}</div>`;
// 复制图片：剪贴板只认 PNG，JPEG 先画到画布上转一下；ClipboardItem 收 Promise，点击的那一下还算数（Safari 也行）
function copyImage(url) {
  const png = (async () => {
    const img = new Image();
    img.src = url;
    await img.decode();
    const cv = Object.assign(document.createElement("canvas"), { width: img.naturalWidth, height: img.naturalHeight });
    cv.getContext("2d").drawImage(img, 0, 0);
    return new Promise((ok) => cv.toBlob(ok, "image/png"));
  })();
  return navigator.clipboard.write([new ClipboardItem({ "image/png": png })])
    .then(() => toast("图片已复制"), () => toast("这个浏览器不让复制图片：用「存到下载文件夹」吧", true));
}
const copyWords = (text, done) => navigator.clipboard.writeText(text)
  .then(() => toast(done, "info"), () => toast("复制没成功：浏览器不让写剪贴板", true));
// 从某个时间开始放这个视频：在视频页就直接打开播放器，别的页面跳到视频页再打开
function playAt(folder, at) {
  if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play", { detail: { folder, at } }));
  else location.href = `/videos?play=${encodeURIComponent(folder)}&t=${Math.floor(at)}`;
}
// 图片查看器：铺满整个页面、盖在助手窗上。单个分镜 = 大图 + 说的话 + 底下一排小图；网格图 = 所有分镜排成网格，点一格看它。
// 右上角 ⋯ 是更多操作（viewerItems）
function viewImages(c, mode, at) {
  // 只放不重复的分镜（和生成的网格图一样）：画面又回到之前某个镜头的那几段不再摆一格，序号 1、2、3……一直数下去
  const shots = (c.shots || []).filter((r) => r.image && !r.repeat);
  if (!shots.length) return;
  const box = el(`<div class="va-lb" role="dialog" aria-modal="true" aria-label="视频分析：${esc(c.title)}"></div>`);
  document.body.append(box);
  let i = Math.max(0, Math.min(at, shots.length - 1));
  // 回到网格图：停在离开时滚到的地方，标出刚才看的那一格（翻到看不见的地方就滚到它在中间）；只在这次打开期间记着
  let gridTop = null, viewed = mode === "one";
  let fromGrid = false;  // 从网格图点进的单个分镜：✕ / Esc 先回网格图，在网格图上再关
  let menuOpen = false;
  const thumb = (r, k, cls) => `<button type="button" class="va-pic ${cls} ${k === i && (mode === "one" || viewed) ? "on" : ""}" data-ui="view" data-go="${k}">
    <img src="${briefUrl(r.image)}" alt="" loading="lazy"><span class="va-no">${esc(r.n)}</span><span class="va-tm">${clockOf(r.start || 0)}</span></button>`;
  const draw = () => {
    const r = shots[i];
    if (box.querySelector(".va-lb-grid")) gridTop = box.querySelector(".va-lb-main").scrollTop;
    const seg = `<span class="va-lb-seg">${[["grid", "网格图"], ["one", "单个分镜"]].map(([m, t]) =>
      `<button type="button" class="${m === mode ? "on" : ""}" data-ui="view" data-mode="${m}">${t}</button>`).join("")}</span>`;
    // 网格图：所有分镜排成一格一格（角标和网格图文件里的一样），点一格看那个分镜
    const main = mode === "grid"
      ? `<div class="va-lb-grid" style="--cols:${Math.min(6, Math.ceil(Math.sqrt(shots.length)))}">${shots.map((x, k) => thumb(x, k, "")).join("")}</div>`
      : `<button type="button" class="va-lb-arrow l" data-ui="view" data-step="-1" ${i ? "" : "disabled"} aria-label="上一个">${icon("chevron")}</button>
         <div class="va-lb-shot"><span class="va-pic big"><img src="${briefUrl(r.image)}" alt=""><span class="va-no">${esc(r.n)}</span><span class="va-tm">${clockOf(r.start || 0)}</span></span>
           <div class="va-lb-say">${shotSaid(r)}</div></div>
         <button type="button" class="va-lb-arrow r" data-ui="view" data-step="1" ${i < shots.length - 1 ? "" : "disabled"} aria-label="下一个">${icon("chevron")}</button>`;
    const items = viewerItems(c, mode, r);
    const more = items.length ? `<span class="va-lb-more-wrap"><button type="button" class="va-lb-more ${menuOpen ? "on" : ""}" data-ui="toggle" data-more aria-label="更多" aria-haspopup="menu" aria-expanded="${menuOpen}">${icon("more")}</button>
        ${menuOpen ? viewerMenu(items) : ""}</span>` : "";
    box.innerHTML = `<div class="va-lb-top"><b>${esc(c.title)}</b><small>${shots.length} 个分镜 · ${clockOf(c.seconds || 0)}</small>${seg}
        ${more}<button type="button" class="va-lb-x" data-ui="close" data-close aria-label="关闭">${icon("x")}</button></div>
      <div class="va-lb-main">${main}</div>
      ${mode === "one" ? `<div class="va-lb-strip">${shots.map((x, k) => thumb(x, k, "")).join("")}</div>` : ""}`;
    box.querySelector(".va-lb-strip .on")?.scrollIntoView({ block: "nearest", inline: "center" });
    if (mode === "grid") {
      const main = box.querySelector(".va-lb-main"), on = box.querySelector(".va-lb-grid .on");
      main.scrollTop = gridTop ?? 0;
      if (on) {
        const a = on.getBoundingClientRect(), m = main.getBoundingClientRect();
        if (a.top < m.top || a.bottom > m.bottom) on.scrollIntoView({ block: "center" });
      }
    }
    const say = box.querySelector(".va-lb-say");  // 字超过三行：底部淡出，滚到底就不淡
    if (say) {
      const fade = () => say.classList.toggle("more", say.scrollTop + say.clientHeight < say.scrollHeight - 2);
      fade();
      say.addEventListener("scroll", fade, { passive: true });
    }
  };
  const close = () => { removeEventListener("keydown", onKey, true); box.remove(); };
  const setMenu = (on) => {
    if (menuOpen === on) return;
    menuOpen = on;
    const main = box.querySelector(".va-lb-main"), top = main.scrollTop;  // 开关菜单不让网格图跳回顶上
    draw();
    box.querySelector(".va-lb-main").scrollTop = top;
  };
  const post = (path, body, done) => api("POST", path, body).then((x) => { if (done) toast(done); return x; }, (e) => toast(e.message, true));
  const run = (act) => {
    const r = shots[i];
    const name = `${c.title} 分镜${r.n}`;
    if (act === "play") { close(); return playAt(c.folder, r.start || 0); }
    if (act === "copy-img") return copyImage(briefUrl(r.image));
    if (act === "copy-text") return copyWords(r.text, "这段话已复制");
    if (act === "copy-all") {
      return copyWords((c.shots || []).filter((x) => x.text).map((x) => `${clockOf(x.start || 0)} ${x.text}`).join("\n"), "文字稿已复制");
    }
    if (act === "save") {
      return post("/api/videos/save-copy", { items: [{ file: r.image, name }] }).then((x) => x && toast(`已存到下载文件夹：${x.saved[0]}`));
    }
    if (act === "save-grids") {
      const many = c.grids.length > 1;
      return post("/api/videos/save-copy", { items: c.grids.map((g, k) => ({ file: g, name: `${c.title} 网格图${many ? k + 1 : ""}` })) })
        .then((x) => x && toast(many ? `${x.saved.length} 张网格图已存到下载文件夹` : `已存到下载文件夹：${x.saved[0]}`));
    }
    if (act === "open") return post("/api/videos/open-file", { file: r.image });
    if (act === "reveal") return post("/api/videos/reveal", { file: r.image });
    if (act === "reveal-grid") return post("/api/videos/reveal", c.grids?.length ? { file: c.grids[0] } : { folder: c.folder });
  };
  const back = () => {
    if (mode === "one" && fromGrid) { mode = "grid"; fromGrid = false; draw(); } else close();
  };
  const go = (k) => {
    if (mode === "grid") fromGrid = true;
    i = Math.max(0, Math.min(shots.length - 1, k)); mode = "one"; viewed = true; menuOpen = false; draw();
  };
  const onKey = (e) => {
    if (e.key === "Escape" && menuOpen) { e.preventDefault(); e.stopPropagation(); setMenu(false); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); back(); }
    else if (e.key.toLowerCase() === "c" && (IS_MAC ? e.metaKey : e.ctrlKey) && mode === "one" && !String(getSelection())) {
      e.preventDefault(); run("copy-img");
    }
    else if (e.key === "ArrowLeft" && mode === "one") { e.preventDefault(); go(i - 1); }
    else if (e.key === "ArrowRight" && mode === "one") { e.preventDefault(); go(i + 1); }
  };
  addEventListener("keydown", onKey, true);
  box.addEventListener("click", (e) => {
    if (e.target.closest(".va-lb-menu [data-command]")) return setMenu(false);  // 设为封面：命令自己做，这里只收起菜单
    const a = e.target.closest("[data-more], .va-lb-menu [data-act]");
    if (a?.dataset.more !== undefined) return setMenu(!menuOpen);
    if (a) { setMenu(false); return run(a.dataset.act); }
    if (menuOpen && clickedOutside(e, ".va-lb-menu")) return setMenu(false);  // 点菜单外面先只收起菜单
    const t = e.target.closest("[data-close], [data-mode], [data-go], [data-step]");
    if (t?.dataset.close !== undefined) return back();
    if (t?.dataset.mode) {
      if (t.dataset.mode === "one" && mode === "grid") fromGrid = true;  // 用顶上的切换进单个分镜：也算从网格图来的
      if (t.dataset.mode === "grid") fromGrid = false;
      mode = t.dataset.mode;
      return draw();
    }
    if (t?.dataset.go) return go(Number(t.dataset.go));
    if (t?.dataset.step) return go(i + Number(t.dataset.step));
    // 点空白处什么都不做：只有右上角的 ✕ 和 Esc 能关（网格图、单个分镜都一样）
  });
  draw();
}
export function cardOf(card, data) {
  const run = { id: data.id, card, tail: card, data, open: false, secAt: performance.now(), answered: late.answersOf(data).length };
  card.addEventListener("click", (e) => {  // 每张卡片管自己的展开，回看旧任务也行
    if (!e.target.closest("[data-toggle]")) return;
    run.open = !run.open;
    card.innerHTML = cardHtml(run);
  });
  card.innerHTML = cardHtml(run);
  return run;
}
// 视频页 ⋯「看分镜和文字稿」：分析过的视频直接打开网格图（卡片数据由 /api/videos/card 给）
window.ShotViewer = { open: (c) => viewImages(c, "grid", 0) };
