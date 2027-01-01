// 它整理出来给你看的：文件、挑视频、找到的片段、拼图 / 列表 / 表格
import { lineOf, noteOpen, wasOpen } from "./resume.js";
import { blocksHtml, hugs, viewerPics } from "./blocks.js";
import { cardHtml } from "./chain.js";
import { active, el, esc, HIT_ROWS, S } from "./core.js";
import { body, head } from "./dom.js";
import { follow } from "./follow.js";
import { answersOf } from "./history.js";
import { mine } from "./talk.js";
import { briefUrl, clockOf, LOADED } from "./video-cards.js";
import { playAt, viewImages } from "./viewer.js";
import { fresh } from "./voice.js";
import { shownUrl } from "./markdown.js";

// ---------------- 下载的文件（浏览器下的文件 + 助手下的视频，一行一个） ----------------
// 在下的那一行整行就是进度条（灰底 = 全部，淡绿 = 已经下好的）；下好了：打开、在文件夹中显示；没下成：红字原因 + 再试一次
const sizeText = (n) => n > 0 ? fileSize(n) : "";
const FILE_POLL_MS = 1000;
// 卡片上放哪几行：助手下的视频（v-）不放，进度在那一步上，详细的在视频页「下载视频」按钮的弹窗里
export const fileRows = (c) => (c.items || []).filter((r) => !String(r.id).startsWith("v-"));
// 标题按内容：全是视频 / 全是图片照直说，混在一起才叫文件（和推到聊天软件的一样）
const KIND_NAMES = { video: "视频", image: "图片", audio: "音频" };
const kindName = (rows) => {
  const kinds = new Set(rows.map((r) => r.kind));
  return kinds.size === 1 ? KIND_NAMES[[...kinds][0]] || "文件" : "文件";
};
export function filesCard(c) {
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
    n.innerHTML = `<h5>${icon("download")}下载的${kindName(rows)}${where}</h5>${rows.map((r) => `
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
      if (b.dataset.f === "videos") S.playHere ? S.playHere({}) : location.href = "/videos?tab=dl";  // 下的视频在「下载的视频」标签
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
  n.moved = (ev) => {
    const hit = rows.filter((r) => r.play === ev.from);
    for (const r of hit) Object.assign(r, { play: ev.to, name: ev.name });
    if (hit.length) draw();
  };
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
export function pickCard(c, done) {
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
export function momentsCard(c) {
  const n = el(`<div class="assist-result va quotable"></div>`);
  const tile = (h, k) => `<button type="button" class="va-pic load" data-ui="view" data-hit="${k}" title="${clockOf(h.start || 0)}–${clockOf(h.end || h.start || 0)}"><img ${LOADED} src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>`;
  // 找到的多（数几次、都找出来）：像网格图那样一格一格全排出来，点一格看那个镜头；少的照旧一处一行
  const many = c.hits.length > HIT_ROWS;
  n.innerHTML = `<div class="va-h">找到的片段<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span><span class="va-num">· ${c.total != null && c.total > c.hits.length ? `${c.hits.length} / 共 ${c.total} 处` : `${c.hits.length} 处`}</span></small></div>
    ${many ? `<div class="va-hits">${c.hits.filter((h) => h.image).map((h) => tile(h, c.hits.indexOf(h))).join("")}</div>` : ""}
    ${(many ? [] : c.hits).map((h, k) => `<div class="va-hit">
      ${h.image ? `<button type="button" class="va-pic load" data-ui="view" data-hit="${k}"><img ${LOADED} src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>` : ""}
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
export function showCard(c) {
  const n = el(`<div class="assist-result va quotable sh sh-${esc(c.view)}${c.view === "blocks" && hugs(c) ? " hug" : ""}"></div>`);
  // 缺画面（这一集没有、这一行没图）放空图，和真图一样大小
  const none = (label) => `<span class="va-pic no-pic">${emptyPic(label)}</span>`;
  const pic = (h, cls = "va-pic") => h?.image ? `<button type="button" class="${cls} load" data-ui="view" data-n="${esc(h.n)}" data-set="${esc(h.set ?? "")}"><img ${LOADED} src="${briefUrl(h.image)}" alt=""><span class="va-no">${esc(h.n)}</span><span class="va-tm">${clockOf(h.start || 0)}</span></button>` : "";
  const count = (c.groups || []).reduce((k, g) => k + g.items.length, 0);  // 几个视频放在一张卡片里：title 是「N 个视频」
  const head = c.title ? `<div class="va-h">${esc(c.heading || "找到的片段")}<small><span class="va-name" title="${esc(c.title)}">${esc(c.title)}</span>${count ? `<span class="va-num">· ${count} 处</span>` : ""}</small></div>`
    : c.heading ? `<div class="va-h">${esc(c.heading)}</div>` : "";
  let body = "";
  if (c.view === "grid") {
    body = (c.groups || []).map((g) => `<div class="sh-seg">${g.title || g.note ? `<div class="sh-seg-h"><b>${esc(g.title)}</b><small>${g.items.length ? `${g.items.length} 个镜头` : "没有"}${g.note ? ` · ${esc(g.note)}` : ""}</small></div>` : ""}
      <div class="sh-strip">${g.items.length ? g.items.map((h) => pic(h)).join("") : none()}</div></div>`).join("");
  } else if (c.view === "list") {
    const imgs = (c.rows || []).some((r) => r.image || r.cover);
    // 下载的视频：整行都能点（悬停整行变浅、封面上出播放键），点哪里都在视频页的播放器里放；行里的网址照旧自己打开
    const cover = (r) => r.cover ? `<span class="va-pic sh-play load"><img ${LOADED} src="/api/videos/thumb/${r.cover.split("/").map(encodeURIComponent).join("/")}" alt="" loading="lazy">${
      r.length ? `<span class="va-tm">${esc(r.length)}</span>` : ""}<span class="sh-play-ic">${icon("play")}</span></span>` : "";
    const row = (tag, cls, r) => `<${tag} class="${cls}${r.cover ? " sh-hit" : ""}"${r.cover ? ` data-ui="nav" role="button" tabindex="0" data-play-video="${esc(r.cover)}" aria-label="播放 ${esc(r.title || r.text || "")}"` : ""}>`;
    // 视频时长：有封面就标在图右下角（同视频页），没图才跟在名字后面
    const len = (r) => r.length && !r.cover ? ` <span class="sh-len">${esc(r.length)}</span>` : "";
    // 上面标题、下面说明；镜头图右下角已经标了开始时间，时间只是那个时就不再写一遍
    const tm = (r) => r.time && !(r.image && r.time.trim() === clockOf(r.start || 0)) ? r.time : "";
    // 带网址的一行：标题是字，下面一行小字是网址本身，只有它能点（新标签页打开）；没有标题就只放这行网址
    const url = (r) => r.url ? `<a class="sh-url" href="${esc(r.url)}" target="_blank" title="${esc(r.url)}" rel="noopener noreferrer">${esc(shownUrl(r.url))}</a>` : "";
    const words = (r) => `${r.title ? `<b class="sh-tt">${esc(r.title)}</b>` : ""}${url(r)}${tm(r) ? `<b>${esc(tm(r))}</b>` : ""}${r.text || len(r) ? `<p>${esc(r.text || "")}${len(r)}</p>` : ""}${r.small ? `<small>${esc(r.small)}</small>` : ""}`;
    // 怎么排是模型挑的（layout）：大图卡片 / 表格 / 一行一条（没写就一行一条）
    const rs = c.rows || [];
    const col = (k) => rs.some((r) => r[k]);
    body = c.layout === "cards" ? `<div class="sh-cards">${rs.map((r) => `${row("div", "", r)}${pic(r) || cover(r) || (imgs ? none() : "")}${words(r)}</div>`).join("")}</div>`
      : c.layout === "table" ? `<div class="sh-tw"><table class="sh-table">${rs.map((r) => `${row("tr", "", r)}${imgs ? `<td class="pic">${pic(r) || cover(r) || none()}</td>` : ""}${
        col("title") ? `<td class="first">${esc(r.title || "")}</td>` : ""}${col("url") ? `<td>${url(r)}</td>` : ""}${
        col("time") ? `<td${col("title") ? "" : ' class="first"'}>${esc(r.time || "")}</td>` : ""}${col("text") ? `<td${col("time") || col("title") ? "" : ' class="first"'}>${esc(r.text || "")}</td>` : ""}${
        col("small") ? `<td>${esc(r.small || "")}</td>` : ""}${col("length") && !imgs ? `<td class="n">${esc(r.length || "")}</td>` : ""}</tr>`).join("")}</table></div>`
      : `<div class="sh-list ${imgs ? "" : "plain"}">${(c.rows || []).map((r) => `${row("div", "sh-row", r)}${imgs ? pic(r) || cover(r) || none() : ""}
      <div>${words(r)}</div></div>`).join("")}</div>`;
  } else if (c.view === "table") {
    body = `<div class="sh-tw"><table class="sh-table">${c.columns?.length ? `<tr>${c.columns.map((x) => `<th>${esc(x)}</th>`).join("")}</tr>` : ""}
      ${(c.cells || []).map((row) => `<tr>${row.map((x, i) => `<td${i === 0 ? ' class="first"' : ""}>${esc(x)}</td>`).join("")}</tr>`).join("")}</table></div>`;
  } else if (c.view === "blocks") {
    body = blocksHtml(c);
  } else if (c.view === "image") {
    const two = (c.images || []).length > 1;
    body = `<div class="sh-big ${two ? "two" : ""}">${(c.images || []).map((h) => `<figure>${pic(h)}${h.caption ? `<figcaption>${esc(h.caption)}</figcaption>` : ""}</figure>`).join("")}</div>`;
  }
  n.innerHTML = head + body;
  n.addEventListener("keydown", (e) => {  // 整行能点的视频：键盘选中按回车 / 空格也放
    const row = e.target.closest?.("[data-play-video]");
    if (row && e.target === row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); playVideo(row.dataset.playVideo); }
  });
  n.addEventListener("click", (e) => {
    const play = e.target.closest("[data-play-video]");
    if (play && !e.target.closest("a[href]")) return playVideo(play.dataset.playVideo);
    const p = e.target.closest("[data-pic]");
    if (p) return viewImages({ title: c.heading || "", pics: viewerPics(c) }, "one", Number(p.dataset.pic));
    const b = e.target.closest("[data-n]");
    if (!b) return;
    const v = c.sets?.[b.dataset.set] ? { ...c, ...c.sets[b.dataset.set] } : c;  // 这个镜头是哪个视频的
    const at = (v.shots || []).filter((r) => r.image && !r.repeat).findIndex((r) => String(r.n) === b.dataset.n);
    viewImages(v, "one", Math.max(0, at));
  });
  return n;
}
export function cardOf(card, data) {
  const run = { id: data.id, card, tail: card, data, open: wasOpen(data.id), line: lineOf(data.id), secAt: performance.now(), answered: answersOf(data).length };
  card.addEventListener("click", (e) => {  // 每张卡片管自己的展开，回看旧任务也行
    if (!e.target.closest("[data-toggle]")) return;
    run.open = !run.open;
    noteOpen(run.id, run.open);
    card.innerHTML = cardHtml(run);
  });
  card.innerHTML = cardHtml(run);
  return run;
}
// 放一个下载的视频：在视频页就地打开播放器，别的页跳过去打开（助手窗开着跟过去）
function playVideo(id) {
  if (S.playHere) return S.playHere({ id });
  if (location.pathname === "/videos") dispatchEvent(new CustomEvent("cw:play-video", { detail: { id } }));
  else location.href = `/videos?tab=dl&open=${encodeURIComponent(id)}`;
}
