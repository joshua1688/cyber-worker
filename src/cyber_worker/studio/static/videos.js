// 视频页：上面「下载的视频」（右上角「下载视频」贴一个链接，回车就下），下面「助手的录像」（游戏一局一个，别的帮手一件事一个；
// 按日期分组、按帮手筛选）。点卡片是播放器：录像能分享（选片段和清晰度，导出到导出文件夹）、在文件夹中显示、删除，自带右上角水印；
// 下载的视频能在文件夹中显示、删除。文件都在项目的 user_data 里（videos/、recordings/、exports/）。
"use strict";

const R = { items: [], games: [], tags: [], enabled: true, tag: "", open: null,
            videos: [], queue: [], pop: false, failed: seenFailures(), series: "",  // series：点开的那部剧（剧集文件夹名）
            edits: [],  // 剪好的视频（助手自动剪辑的结果，user_data/edits）
            tab: (() => { try { const t = localStorage.getItem("cw.videoTab"); return t === "rec" || t === "cut" ? t : "dl"; } catch { return "dl"; } })() };
// 三个标签：下载的视频（dl）/ 助手的录像（rec）/ 剪好的视频（cut），一次只看一块；记住上次看的那个

const enc = (id) => id.split("/").map(encodeURIComponent).join("/");
const kindOf = (it) => (it.cut ? "cut" : it.dl ? "dl" : "rec");
const argsAttr = (o) => escapeHtml(JSON.stringify(o));  // data-args 里的 JSON
const videoUrl = (it) => it.src || (it.cut ? `/api/edits/file/${enc(it.id)}` : it.dl ? `/api/videos/file/${enc(it.id)}` : `/api/recordings/video/${enc(it.id)}`);
// 换过封面的带上换的时间：同一个地址浏览器会用缓存里的旧图
const thumbUrl = (it) => (it.cut ? `/api/edits/thumb/${enc(it.id)}` : it.dl ? `/api/videos/thumb/${enc(it.id)}${it.cover_at ? `?v=${it.cover_at}` : ""}` : `/api/recordings/thumb/${enc(it.id)}`);
const ACTIVE = new Set(["queued", "running", "choose"]);

const clock = (sec) => clockText(Math.round(sec || 0));

const size = (bytes) => fileSize(bytes);

const totalSize = (list) => size(list.reduce((n, it) => n + (it.bytes || 0), 0));
// 清晰度按标准档位说（视频平台的叫法）：取短边和「长边 × 9/16」里大的那个，再归到最近的档位。
// 竖屏 1080×1920 是 1080p；宽银幕 1280×590 按宽度算是 720p，不是 590p
const resOf = (it) => resLabel(it.width, it.height);

function dayLabel(day) {
  const d = new Date(`${day}T00:00:00`), now = new Date();
  const diff = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - d) / 86400000);
  return diff === 0 ? "今天" : diff === 1 ? "昨天" : `${d.getMonth() + 1} 月 ${d.getDate()} 日`;
}

const timeOf = (it) => ((it.dl ? it.at : it.started) || "").slice(11, 16);
const whenOf = (it) => `${dayLabel((it.dl ? it.at : it.day).slice(0, 10))} ${timeOf(it)}`;
const tailOf = (it) => (it.partial ? " · 没录完" : it.score != null ? ` · ${it.score} 分` : "");
// 游戏一局一个（第 N 局）；别的帮手一件事一个（标题是那件事）；下载的视频用它自己的标题
const titleOf = (it) => (it.dl ? it.title : it.round == null ? `${it.title || it.game}${tailOf(it)}` : `第 ${it.round} 局${tailOf(it)}`);
const fullTitle = (it) => (it.dl || it.round == null ? titleOf(it) : `${it.game} · ${titleOf(it)}`);

async function load() {
  const [r, v, c] = await Promise.all([api("GET", "/api/recordings"), api("GET", "/api/videos"),
                                       api("GET", "/api/edits").catch(() => ({ items: [] })), loadDisk()]);
  Object.assign(R, { items: r.items, games: r.games, tags: r.tags || [], enabled: r.enabled, maxBytes: r.max_bytes || 0,
                     videos: v.items.map((x) => ({ ...x, dl: true })),
                     edits: c.items.map((x) => ({ ...x, dl: true, cut: true })) });
  takeQueue(v.queue);
  if (R.tag && !R.tags.some((t) => t.name === R.tag)) R.tag = "";
  render();
}

// 卡片：清晰度是缩略图右上角的角标、时长在右下角；下面一行左边时间、右边大小。
// 剪好的视频：时长是剪后的，下面一行左边「原片 9:43 · 剪掉 6 分 25 秒」
function card(it, title) {
  const res = it.cut ? "" : resOf(it), part = watchedPart(it);
  const line = it.cut ? `<span class="vid-from">原片 ${clock(it.source_seconds)} · <em>剪掉 ${spanText(Math.max(0, Math.round(it.source_seconds || 0) - Math.round(it.seconds || 0)))}</em></span>`
    : `<span>${whenOf(it)}</span>`;
  return `<button type="button" class="vid-card" data-command="video.play" data-args="${argsAttr({ id: it.id, kind: kindOf(it) })}">
      <span class="vid-thumb">${it.thumb ? `<img src="${thumbUrl(it)}" alt="" loading="lazy">` : ""}
        ${res ? `<span class="vid-res">${res}</span>` : ""}<span class="vid-dur">${clock(it.seconds)}</span>${part ? `<span class="vid-prog"><i style="width:${(part * 100).toFixed(1)}%"></i></span>` : ""}</span>
      <span class="vid-meta"><b title="${escapeHtml(title)}">${escapeHtml(title)}</b><span class="vid-line">${line}<span class="vid-size">${size(it.bytes)}</span></span></span>
    </button>`;
}

// ---------------- 剧集：一次抓了好几个的放在一个剧集文件夹里，视频页上叠成一张卡片，点开是各集 ----------------
const natural = (a, b) => a.localeCompare(b, "zh", { numeric: true });
// 下载的视频按剧集分组：单个视频一项，一部剧一项（放在它最新那一集的位置）
function shelves() {
  const out = [], seen = new Map();
  for (const it of R.videos) {
    if (!it.series) { out.push({ it }); continue; }
    let s = seen.get(it.series);
    if (!s) seen.set(it.series, s = { name: it.series, title: it.series_title || it.series, eps: [] }), out.push(s);
    s.eps.push(it);
  }
  for (const s of seen.values()) s.eps.sort((a, b) => natural(a.id, b.id)), s.cut = sharedAffix(s.eps.map((it) => it.title));
  return out;
}
// 一批标题共有的开头 / 结尾（网站加的「『中文｜在线观看』…… - 网站名」、剧名），只在空格、标点处切开
const EDGE = /[\s\p{P}\p{S}]/u;
const OPEN = /\p{Ps}|\p{Pi}/u, CLOSE = /\p{Pe}|\p{Pf}/u, WORDY = /[\p{L}\p{N}]/u;
function sharedAffix(titles) {
  if (titles.length < 2) return [0, 0];
  const a = titles[0], minLen = Math.min(...titles.map((t) => t.length));
  let pre = 0, suf = 0;
  while (pre < minLen && titles.every((t) => t[pre] === a[pre])) pre++;
  while (pre > 0 && (!EDGE.test(a[pre - 1]) || OPEN.test(a[pre - 1]))) pre--;  // 退到标点 / 空格后面，不停在左括号后
  if (!WORDY.test(a.slice(0, pre))) pre = 0;  // 共有的只剩标点：不算
  while (suf < minLen - pre && titles.every((t) => t[t.length - 1 - suf] === a[a.length - 1 - suf])) suf++;
  while (suf > 0 && (!EDGE.test(a[a.length - suf]) || CLOSE.test(a[a.length - suf]))) suf--;  // 退到标点 / 空格前面，不从右括号起
  if (!WORDY.test(a.slice(a.length - suf))) suf = 0;
  return titles.every((t) => t.length - pre - suf >= 2) ? [pre, suf] : [0, 0];
}
// 剧里的一集叫什么：去掉各集共有的开头结尾（「山野厨房 第2集」→「第2集」），再去掉开头的剧名
const SEP = /^[\s\-–—|｜·:：]+|[\s\-–—|｜·:：]+$/g;
function epName(s, it) {
  const [pre, suf] = s.cut || [0, 0], t = it.title.slice(pre, it.title.length - suf).replace(SEP, "") || it.title;
  return t.startsWith(s.title) && t.length > s.title.length ? t.slice(s.title.length).replace(SEP, "") : t;
}
// 看到哪一集：最近看过的那集；看完了就是下一集。都没看过 = 第一集（fresh）
function nowEp(s) {
  const watched = s.eps.map((it) => [it, watchOf(it)]).filter(([, w]) => w).sort((a, b) => b[1].at - a[1].at);
  if (!watched.length) return { it: s.eps[0], fresh: true };
  const [it, w] = watched[0], next = s.eps[s.eps.indexOf(it) + 1];
  return w.done && next ? { it: next, fresh: false } : { it, fresh: false };
}
// 卡片上「看到哪一集」：集名短就写集名，裁不短（各集标题差得多）就写第几集；一行放不下末尾省略，悬停看全名
const EP_NAME_MAX = 10;
function atEp(s, it) {
  const name = epName(s, it), short = name.length <= EP_NAME_MAX ? name : `第${s.eps.indexOf(it) + 1}集`;
  return `<span class="vid-at" title="${escapeHtml(name)}">看到${escapeHtml(short)}</span>`;
}
function seriesCard(s) {
  const { it, fresh } = nowEp(s), part = watchedPart(it), res = resOf(s.eps[0]);
  return `<button type="button" class="vid-card vid-stack" data-ui="nav" data-series="${escapeHtml(s.name)}">
      <span class="vid-thumb">${s.eps[0].thumb ? `<img src="${thumbUrl(s.eps[0])}" alt="" loading="lazy">` : ""}
        ${res ? `<span class="vid-res">${res}</span>` : ""}<span class="vid-count">${icon("layers")}${s.eps.length} 集</span>
        ${part ? `<span class="vid-prog"><i style="width:${(part * 100).toFixed(1)}%"></i></span>` : ""}</span>
      <span class="vid-meta"><b title="${escapeHtml(s.title)}">${escapeHtml(s.title)}</b><span class="vid-line">
        ${fresh ? `<span class="vid-at">${whenOf(s.eps[s.eps.length - 1])}</span>` : atEp(s, it)}<span class="vid-size">${totalSize(s.eps)}</span></span></span>
    </button>`;
}
// 点开的一部剧：一行「下载的视频 › 剧名 ｜ [N 集] [多大]」，右边绿色「继续看 某集」（太长截断，悬停看全名）；
// 点「下载的视频」回去。下面每集一张卡片
function seriesView(s) {
  const { it, fresh } = nowEp(s), ep = escapeHtml(epName(s, it));
  const chips = [`${s.eps.length} 集`, totalSize(s.eps)].map((x) => `<span>${x}</span>`).join("");
  return `<div class="vid-crumb"><button type="button" class="vid-up" data-ui="nav" data-act="series-back">下载的视频</button>
      <span class="vid-sep">${icon("chevron")}</span><h2 title="${escapeHtml(s.title)}">${escapeHtml(s.title)}</h2>
      <span class="vid-bar-sep"></span><span class="vid-chips">${chips}</span><span class="grow"></span>
      <button type="button" class="btn primary vid-cont" data-command="video.play" data-args="${argsAttr({ id: it.id, kind: "dl" })}" title="${ep}">${icon("play")}<span>${fresh ? `从 ${ep} 开始看` : `继续看 ${ep}`}</span></button></div>
    <div class="vid-grid">${s.eps.map((x) => card(x, epName(s, x))).join("")}</div>`;
}

function render() {
  const shown = R.items.filter((it) => !R.tag || it.tag === R.tag);
  const days = [...new Set(shown.map((it) => it.day))];
  // 标签 = 游戏名 / 任务的类别（后台归的）；只有一个标签、又盖住了全部录像时不出（点了也一样）
  const useful = R.tags.length > 1 || (R.tags.length === 1 && R.items.some((it) => !it.tag));
  const chips = useful ? `<div class="vid-filter" role="radiogroup" aria-label="按类别筛选">
      ${["", ...R.tags.map((t) => t.name)].map((g) => `<button type="button" data-ui="nav" data-tag="${escapeHtml(g)}" class="${R.tag === g ? "on" : ""}">${g ? escapeHtml(g) : "全部"}</button>`).join("")}
    </div>` : "";
  const empty = `<div class="vid-empty">${icon("video")}<b>还没有视频</b>
      <p class="muted">${R.enabled ? "点右上角「下载视频」贴个链接；助手干活时也会自动录下来" : "点右上角「下载视频」贴个链接；自动录像关着，在 设置 › 录像与直播 里打开"}</p></div>`;
  const shelf = shelves(), open = shelf.find((x) => x.eps && x.name === R.series);
  if (!open) R.series = "";  // 那部剧没了（删光了、挪走了）：回到列表
  const none = (what) => `<div class="vid-empty">${icon("video")}<b>${what}</b></div>`;
  const downloads = R.videos.length ? `<div class="vid-grid">${shelf.map((x) => (x.eps ? seriesCard(x) : card(x.it, x.it.title))).join("")}</div>`
    : none("还没有下载的视频，点右上角「下载视频」贴个链接");
  const recordings = R.items.length ? `${chips}
      ${days.map((day) => `<section class="vid-day"><h3>${dayLabel(day)}</h3><div class="vid-grid">
        ${shown.filter((it) => it.day === day).map((it) => card(it, R.games.length > 1 && !R.tag ? fullTitle(it) : titleOf(it))).join("")}
      </div></section>`).join("")}` : none(R.enabled ? "还没有录像，助手干活时会自动录下来" : "还没有录像：自动录像关着，在 设置 › 录像与直播 里打开");
  const tab = R.tab === "rec" || R.tab === "cut" ? R.tab : "dl";
  const meta = tabMeta(tab, shelf);  // videos-space.js
  const edited = R.edits.length ? `<div class="vid-grid">${R.edits.map((it) => card(it, it.title)).join("")}</div>`
    : none("还没有剪好的视频。跟助手说「把某个视频自动剪一下」，或者在视频的 ⋯ 里点「自动剪辑」，剪好的放在这里");
  const tabs = `<div class="vid-tabs"><div class="show-tabs" role="tablist" aria-label="看哪一块">
      ${[["dl", "下载的视频"], ["rec", "助手的录像"], ["cut", "剪好的视频"]].map(([k, t]) => `<button type="button" role="tab" data-command="video.tab" data-args='{"tab":"${k}"}'
        data-tab="${k}" class="${tab === k ? "on" : ""}" aria-selected="${tab === k}">${t}</button>`).join("")}</div>
      <span class="vid-meta">${meta}</span></div>`;
  // 点进一部剧：页面上只有这部剧的各集，标签收起（顶上一行「下载的视频 › 剧名」回去）
  const content = open ? seriesView(open) : tabs + diskBanner() + (tab === "dl" ? downloads : tab === "cut" ? edited : recordings);
  $("#vid-main").innerHTML = `<div class="apps-inner">
    <div class="apps-head"><div><h1>视频</h1></div><span class="grow"></span>
      <span class="dl-wrap"><button type="button" class="btn primary dl-open" data-ui="toggle" data-act="dl-open">${dlFace()}<span class="dl-fill" aria-hidden="true">${dlFace()}</span></button>
        <div class="dl-pop" id="dl-pop" ${R.pop ? "" : "hidden"}></div></span></div>
    ${R.videos.length || R.items.length || R.edits.length ? content : empty}
  </div>`;
  hydrateIcons($("#vid-main"));
  renderPop(true);
}

// ---------------- 下载视频（右上角的弹窗） ----------------

// 按钮本身当进度条：下载时底色压暗、亮色从左往右长到下好的比例，箭头一直往下落；字分两层（亮色上一层、暗底上一层）
const dlFace = () => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path class="dl-arrow" d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/></svg><span class="dl-label">下载视频</span>`;
const DONE_HOLD = 1200;  // 下好了：长满停一下再变回「下载视频」
let dlHold = null, dlWas = false;
function dlButton(active) {
  const btn = $(".dl-open");
  if (!btn) return;
  // 同时下好几个：按正在下的加起来算（知道大小的那几个），和浏览器同时下几个文件一样
  const sized = active.filter((q) => q.status === "running" && q.total);
  const total = sized.reduce((n, q) => n + q.total, 0);
  // 真在下（有字节进来）才动：还在网页里找视频、等你挑、排着队的都不算
  let going = active.some((q) => q.status === "running" && q.got > 0), p = total ? Math.min(1, sized.reduce((n, q) => n + q.got, 0) / total) : 0;
  if (!going && dlWas && R.queue.some((q) => q.status === "done")) {  // 刚下完：满格留一下
    clearTimeout(dlHold);
    dlHold = setTimeout(() => { dlHold = null; dlButton(R.queue.filter((q) => ACTIVE.has(q.status))); }, DONE_HOLD);
  }
  dlWas = going;
  if (!going && dlHold) going = true, p = 1;
  btn.classList.toggle("going", going);
  btn.style.setProperty("--p", `${(p * 100).toFixed(1)}%`);
  btn.querySelectorAll(".dl-label").forEach((n) => { n.textContent = going ? "下载中" : "下载视频"; });
}

// 已经提示过的下载失败：记在本地，刷新、换页回来不再弹（失败项会一直留在队列里，直到下一批链接）
function seenFailures() {
  try { return new Set(JSON.parse(localStorage.getItem("cw.dlSeen")) || []); } catch { return new Set(); }
}

function takeQueue(queue) {
  let fresh = false;
  for (const q of queue) {  // 这一批里新失败的：说一声（弹窗关着也知道）
    if (q.status === "failed" && !R.failed.has(q.id)) {
      R.failed.add(q.id); fresh = true;
      if (q.nospace) noSpace(q); else toast(`${q.name}：${q.error}`, true);  // 放不下：拦一下，能直接去挑几个删
    }
  }
  if (fresh || R.failed.size) {  // 只留队列里还在的，不越攒越多
    const ids = new Set(queue.map((q) => q.id));
    R.failed = new Set([...R.failed].filter((id) => ids.has(id)));
    try { localStorage.setItem("cw.dlSeen", JSON.stringify([...R.failed])); } catch {}
  }
  R.queue = queue;
  for (const q of queue) {  // 在这里贴的链接，网页里有好几个视频：弹窗关着也打开，让你挑（助手下的在聊天里挑）
    if (q.status !== "choose" || q.by === "assistant" || (R.asked ||= new Set()).has(q.id)) continue;
    R.asked.add(q.id);
    if (!R.pop) setTimeout(() => openPop(true), 0);
  }
}

// 网页里有好几个视频、等你挑：这一项换成勾选列表（默认勾上第一个，最长的那个）
function pickOf(q) { return (R.picks ||= {})[q.id] ||= PickList.all(pickData(q)); }
const pickData = (q) => ({ title: q.page_title, page: q.url, items: q.choices });

function statusRow(q) {
  if (q.status === "choose") return `<div class="dl-pick" data-pick-id="${q.id}">${PickList.html(pickData(q), pickOf(q))}</div>`;
  const pct = q.total ? Math.floor((100 * q.got) / q.total) : 0;
  const eta = q.speed > 0 && q.total ? Math.max(1, Math.round((q.total - q.got) / q.speed)) : 0;
  // 一行的样子同聊天里的下载卡片：左边是文件类型的小方块，在下的那一行整行就是进度条
  const who = q.by === "assistant" ? "助手下的" : "";  // 在聊天里叫助手下的：这里一样看得到、停得了
  const sizes = q.total ? `${size(q.got)} / ${size(q.total)}` : q.got ? size(q.got) : q.stage || "连接中";
  const left = eta ? `还要 ${eta < 60 ? `${eta} 秒` : `${Math.round(eta / 60)} 分钟`}` : "";
  const sub = q.status === "done" ? escapeHtml([who, q.host, clock(q.seconds), q.height ? `${q.height}p` : ""].filter(Boolean).join(" · "))
    : q.status === "running" ? (q.total ? `<b>${pct}%</b> · ` : "") + escapeHtml([who, sizes, left].filter(Boolean).join(" · "))
    : q.status === "failed" ? `<span class="bad">${escapeHtml(q.error || "没下成")}</span>`
    : escapeHtml([who, q.host, q.status === "stopped" ? "已停下" : "排队中"].filter(Boolean).join(" · "));
  const act = ACTIVE.has(q.status) ? `<button type="button" class="dl-act" data-command="video.stop" data-args="${argsAttr({ id: q.id })}" title="${q.status === "running" ? "停下" : "移除"}">${icon(q.status === "running" ? "stop" : "x")}</button>`
    : q.status === "done" ? `<button type="button" class="dl-act" data-command="video.reveal" data-args="${argsAttr({ id: q.file })}" title="在文件夹中显示">${icon("folder")}</button>` : "";
  return `<div class="dl-it${q.status === "running" ? " going" : ""}" style="--p:${pct}%"><span class="dl-lead"><span class="dl-ft">MP4</span></span><div class="dl-n"><b title="${escapeHtml(q.url)}">${escapeHtml(q.name)}</b>
      <small>${sub}</small></div>${act ? `<div class="dl-acts">${act}</div>` : ""}${q.status === "done" ? `<span class="dl-ok">下好了</span>` : ""}</div>`;
}

function recentRow(it) {
  const lead = it.thumb ? `<img class="dl-thumb" src="${thumbUrl(it)}" alt="">` : `<span class="dl-thumb" style="background:hsl(${hueOf(it.title)} 55% 45%)">${escapeHtml(it.title.slice(0, 1))}</span>`;
  let host = "";
  try { host = it.url ? new URL(it.url).hostname : ""; } catch { host = ""; }
  return `<div class="dl-it"><span class="dl-lead">${lead}</span><div class="dl-n"><b>${escapeHtml(it.title)}</b>
      <small>${escapeHtml([host, whenOf(it)].filter(Boolean).join(" · "))}</small></div>
    <div class="dl-acts">${it.url ? `<button type="button" class="dl-act" data-command="video.download" data-args="${argsAttr({ url: it.url })}" title="再下一次">${icon("refresh")}</button>` : ""}
      <button type="button" class="dl-act" data-command="video.reveal" data-args="${argsAttr({ id: it.id })}" title="在文件夹中显示">${icon("folder")}</button></div></div>`;
}

// 弹窗分两块：上面输入框（重画页面时不动，打到一半的字不丢），下面列表（正在下的这一批，或最近下过的）
function renderPop(full) {
  const pop = $("#dl-pop");
  if (!pop) return;
  pop.hidden = !R.pop;
  if (full || !pop.querySelector(".dl-list")) {
    const draft = R.draft || "";
    pop.innerHTML = `<div class="dl-in">${icon("link")}<input id="dl-text" type="text" placeholder="粘贴视频链接" spellcheck="false" autocomplete="off" value="${escapeHtml(draft)}">
        <button type="button" class="dl-go" data-command="video.download" title="下载">${icon("download")}</button></div>
      <div class="dl-list"></div>`;
    hydrateIcons(pop);
  }
  const active = R.queue.filter((q) => ACTIVE.has(q.status));
  dlButton(active.filter((q) => q.status !== "choose"));  // 弹窗关着也看得到：正在下的下到哪了（等你挑的不算在下）
  const list = pop.querySelector(".dl-list");
  if (active.length) {
    const done = R.queue.filter((q) => q.status === "done").length;  // 同时下几个：数下好了几个
    const head = active.some((q) => q.status !== "choose")  // 只是在等你挑：不显示「下载中」那一行
      ? `<div class="dl-lh"><span>下载中 · 已好 ${done} / ${R.queue.length}</span>
        <button type="button" class="linkish" data-command="video.stop">全部停下</button></div>` : "";
    list.innerHTML = head + R.queue.map(statusRow).join("");
  } else {
    const recent = R.videos.slice(0, 5);
    list.innerHTML = recent.length ? `<div class="dl-lh"><span>最近下过</span></div>${recent.map(recentRow).join("")}` : "";
  }
  hydrateIcons(list);
}

function openPop(on) {
  R.pop = on;
  renderPop(false);
  if (on) setTimeout(() => $("#dl-text")?.focus(), 0);
}

// 一次一个链接：框里多粘了别的字，只取第一段
const oneLink = (text) => (text || "").trim().split(/\s+/).filter(Boolean).slice(0, 1);

async function startDownload(urls) {
  if (!urls.length) throw new Error("先贴一个视频链接");
  await Commands.server("video.download", { url: urls[0] });
  R.draft = "";
  const box = $("#dl-text");
  if (box) box.value = "";
  attempt(refreshVideos);
}

let refreshing = null;
async function refreshVideos() {
  if (refreshing) return refreshing;  // 进度事件每秒好几个：同一时间只取一次
  refreshing = (async () => {
    const v = await api("GET", "/api/videos");
    const before = R.videos.map((x) => x.id + x.shots).join("|");
    R.videos = v.items.map((x) => ({ ...x, dl: true }));
    takeQueue(v.queue);
    if (R.videos.map((x) => x.id + x.shots).join("|") !== before) { await loadDisk(); render(); } else renderPop(false);
  })();
  try { await refreshing; } finally { refreshing = null; }
}

// ---------------- 播放器 ----------------

// 进度条只标高光时刻（破纪录、一次大爆发、连着得分）；以前录的普通得分、输了的标记不显示
const HIGHLIGHTS = new Set(["best", "big", "streak"]);
function marksHtml(it) {
  const marks = (it.marks || []).filter((m) => HIGHLIGHTS.has(m.kind));
  if (!it.seconds || !marks.length) return "";
  return `<div class="vid-marks">${marks.map((m) =>
    `<button type="button" class="vid-mark" data-ui="view" style="left:${(100 * m.t / it.seconds).toFixed(2)}%"
       data-seek="${m.t}" title="${escapeHtml(`${clock(m.t)} ${m.text || ""}`)}"></button>`).join("")}</div>`;
}

// 看到哪（视频平台的续播）：每个视频一条 {t 看到第几秒, d 总长, at}，存在这个浏览器里。
// 看了不到 MIN_WATCH 秒不记；看到 DONE_AT 以后算看完（卡片满条，下次从头放）
const WATCH_KEY = "cw.watch", MIN_WATCH = 10, DONE_AT = 0.95, WATCH_MAX = 500, SAVE_EVERY = 5;
const watchKey = (it) => `${it.cut ? "c" : it.dl ? "v" : "r"}:${it.id}`;
function watchedAll() {
  try { return JSON.parse(localStorage.getItem(WATCH_KEY)) || {}; } catch { return {}; }
}
// 视频搬进各自的文件夹以前，编号只是文件名：以前看到哪的记录照样认
const watchOf = (it) => { const all = watchedAll(); return all[watchKey(it)] || (it.dl && all[`v:${it.id.split("/").pop()}`]) || null; };
function remember(it, t, d) {
  if (it.loose) return;  // 不在视频库里的（审核那条你自己加的视频）：不记看到哪
  const all = watchedAll(), k = watchKey(it);
  if (!(d > 0) || t < MIN_WATCH) delete all[k];
  else all[k] = { t: Math.round(t), d: Math.round(d), done: t >= d * DONE_AT, at: Date.now() };
  const keys = Object.keys(all);
  if (keys.length > WATCH_MAX) keys.sort((a, b) => all[a].at - all[b].at).slice(0, keys.length - WATCH_MAX).forEach((x) => delete all[x]);
  try { localStorage.setItem(WATCH_KEY, JSON.stringify(all)); } catch {}
}
const watchedPart = (it) => { const w = watchOf(it); return w ? (w.done ? 1 : Math.min(1, w.t / w.d)) : 0; };

// 音量：记住上次的大小和是否静音
const VOL_STEP = 0.1;
const WHEEL_STEP = 0.05;  // 滚轮一格调多少音量（桌面播放器常见的 5%）
const WHEEL_PX = 40;      // 触控板滑这么多像素算一格（它一次只发很小的一点）
function savedVolume() {
  try { return { v: Math.min(1, Math.max(0, Number(localStorage.getItem("cw.videoVolume") ?? 1))), m: localStorage.getItem("cw.videoMuted") === "1" }; }
  catch { return { v: 1, m: false }; }
}

const RATES = [0.5, 0.75, 1, 1.25, 1.5, 2];
const SKIP = 5;  // ← → 一次跳几秒
const IDLE_MS = 3000;  // 全屏播放时鼠标多久不动就藏起控制条

// 剧集里的下一集（不是剧集里的、已经是最后一集 = null）
function nextEp(it) {
  const s = it.dl && it.series ? shelves().find((x) => x.eps && x.name === it.series) : null;
  return s ? s.eps[s.eps.indexOf(it) + 1] || null : null;
}

// ---------------- 过程记录（助手录像右边一栏） ----------------

// 一件事做到哪一步：你的原话、插的话、每一步想了什么 / 做了什么 / 用了几秒，播到哪一步亮到哪一步，点一步跳过去。
// 录像开始前（后台搜索、读网页，没有画面）单独一组，没有时间点。调试模式录的还能看每一步发给模型的完整内容。
const TRACE_W = 340;
function traceSide(dlg, it, v) {
  const aside = document.createElement("aside");
  aside.className = "tr";
  aside.innerHTML = `<div class="tr-h">过程</div>`;
  const body = dlg.querySelector(".vid-body"), wrap = document.createElement("div");
  wrap.className = "tr-wrap";
  body.before(wrap);
  wrap.append(body, aside);
  dlg.classList.add("traced");
  const fitHeight = () => { aside.style.height = `${body.getBoundingClientRect().height}px`; };
  new ResizeObserver(fitHeight).observe(body);
  let tr = null, open = -1, cur = -2;
  const secs = (x) => (x == null ? "—" : `${Math.round(x)} 秒`);
  const total = (s) => (s.think_s || 0) + (s.act_s || 0);
  const rate = (v) => (v == null ? "<b>—</b>" : `<b>${v}</b> tok/s`);
  const more = (s, i) => `<div class="tr-more">想了 <b>${secs(s.think_s)}</b> · 动手 <b>${secs(s.act_s)}</b>
    <br>读提示 ${rate(s.pre)} · 出字 ${rate(s.dec)}
    ${s.prompts ? `<button type="button" class="tr-link" data-ui="view" data-prompts="${i}">看发给模型的完整内容 ›</button>` : ""}</div>`;
  const row = (s, i) => `<div class="tr-row${s.t == null ? " pre" : ""}${s.ok ? "" : " bad"}${i === open ? " open" : ""}" data-i="${i}" data-ui="view" role="button" tabindex="0">
    <span class="tm">${s.t == null ? "" : clock(s.t)}</span><span class="dd">${escapeHtml(s.did)}</span><span class="sec">${secs(total(s))}</span>
    ${s.think ? `<span class="th">${escapeHtml(s.think)}</span>` : ""}${i === open ? more(s, i) : ""}</div>`;
  // 干活时你说的（插话、闲话）：照助手窗思考链里插话那一行，按录像里的时刻排在步骤中间，下面灰字是回的那句
  const ta = () => ({ 男: "他", 女: "她" })[Growth.load()?.gender] || "它";
  const sayRow = (x, k) => `<div class="tr-row tr-you" data-k="${k}" data-ui="view" role="button" tabindex="0">
    <span class="tm">${x.t == null ? "" : clock(x.t)}</span><span class="dd">${icon("chat")}<span>你：${escapeHtml(x.text)}</span></span><span class="sec"></span>
    ${x.reply ? `<span class="th">${ta()}：${replyHtml(x.reply, x.sticker, "tr-stk")}</span>` : ""}</div>`;
  const list = () => {
    let h = "", before = false, k = 0;
    const talk = tr.talk || [];
    const said = (upTo) => { while (k < talk.length && (talk[k].t == null || (upTo != null && talk[k].t < upTo))) { h += sayRow(talk[k], k); k++; } };
    tr.steps.forEach((s, i) => {
      if (s.t == null && !before && i === 0) { h += `<div class="tr-sep">录像开始前（在后台做的）</div>`; before = true; }
      if (s.t != null && before) { said(null); h += `<div class="tr-sep">录像里</div>`; before = false; }
      if (s.t != null) said(s.t);
      h += row(s, i);
    });
    while (k < talk.length) { h += sayRow(talk[k], k); k++; }
    return h;
  };
  const sum = () => { const t = tr.steps.reduce((a, s) => a + total(s), 0); return `${tr.steps.length} 步 · ${t >= 60 ? `${Math.floor(t / 60)} 分 ` : ""}${Math.round(t % 60)} 秒`; };
  const draw = () => {
    aside.innerHTML = `<div class="tr-h">过程<small>${sum()}</small></div><div class="tr-ask">${escapeHtml(tr.text)}</div>
      <div class="tr-list">${list()}</div>${tr.answer ? `<div class="tr-ans"><b>${tr.status === "failed" ? "没做成" : "回答"}</b>${escapeHtml(tr.answer)}</div>` : ""}`;
    cur = -2;
    mark(true);
  };
  // 播到哪一步：最后一个开始时间不晚于现在的那步亮，自动滚到中间；进度条上那道刻度也亮
  const mark = (scroll) => {
    if (!tr) return;
    const now = v.currentTime;
    const at = tr.steps.reduce((k, s, i) => (s.t != null && s.t <= now + 0.05 ? i : k), -1);
    // 你说的那句在这一步之后、还没到下一步：亮它（键 "k3"），不亮步骤
    const st = at >= 0 ? tr.steps[at].t : -1;
    const sk = (tr.talk || []).reduce((k, x, n) => (x.t != null && x.t <= now + 0.05 && x.t >= st ? n : k), -1);
    const key = sk >= 0 ? `k${sk}` : at;
    if (key === cur) return;
    cur = key;
    aside.querySelectorAll(".tr-row").forEach((r) => r.classList.toggle("on", sk >= 0 ? r.dataset.k === String(sk) : r.dataset.i !== undefined && Number(r.dataset.i) === at));
    dlg.querySelectorAll(".tr-tick").forEach((t) => t.classList.toggle("on", sk < 0 && Number(t.dataset.i) === at));
    const l = aside.querySelector(".tr-list"), on = aside.querySelector(".tr-row.on");
    if (l && on && (scroll || !l.matches(":hover"))) l.scrollTo({ top: on.offsetTop - l.offsetTop - l.clientHeight / 2 + on.offsetHeight / 2, behavior: scroll ? "auto" : "smooth" });
  };
  const ticks = () => {
    const dur = v.duration || it.seconds || 0, track = dlg.querySelector(".vid-track");
    track.querySelectorAll(".tr-tick").forEach((t) => t.remove());  // 步骤刻度和你说话的标记
    if (!dur) return;
    tr.steps.forEach((s, i) => {
      if (s.t == null || s.t > dur) return;
      const t = document.createElement("i");
      t.className = "tr-tick";
      t.dataset.i = i;
      t.style.left = `${(100 * s.t / dur).toFixed(2)}%`;
      track.append(t);
    });
    // 你说话的地方（开始打字那一刻）：进度条上一道橙黄竖线 + 上方一个聊天小气泡，鼠标放上去看说了什么，点它跳过去
    (tr.talk || []).forEach((x) => {
      if (x.t == null || x.t > dur) return;
      const line = document.createElement("i");
      line.className = "tr-tick tr-say-line";
      line.style.left = `${(100 * x.t / dur).toFixed(2)}%`;
      track.append(line);
      const b = document.createElement("button");
      b.type = "button";
      b.dataset.ui = "view";
      b.className = "tr-tick tr-say";
      b.title = `你：${x.text}`;
      b.innerHTML = icon("chat");
      b.style.left = `${(100 * x.t / dur).toFixed(2)}%`;
      ["pointerdown", "mousedown"].forEach((ev) => b.addEventListener(ev, (e) => e.stopPropagation()));  // 不当成拖进度条
      b.addEventListener("click", (e) => { e.stopPropagation(); v.currentTime = x.t; v.play(); });
      track.append(b);
    });
    cur = -2; mark(false);
  };
  // 调试模式记下的：这一步发给模型的全文和模型回的原话（一步里问了几次就有几份）
  const textOf = (c) => (Array.isArray(c) ? c.map((p) => (p.type === "text" ? p.text : "[图片]")).join("\n") : String(c ?? ""));
  const showPrompts = async (i) => {
    const s = tr.steps[i];
    aside.innerHTML = `<div class="tr-back"><button type="button" class="icon-btn" data-ui="nav" data-back title="回到过程">‹</button>第 ${i + 1} 步 · ${escapeHtml(s.did)}</div><div class="tr-code">正在读取…</div>`;
    let got;
    try { got = await api("GET", `/api/recordings/prompts/${enc(it.id)}?step=${i}`); } catch (e) { aside.querySelector(".tr-code").textContent = e.message; return; }
    const asks = got.exchanges || [];
    const sent = asks.map((x, k) => `${asks.length > 1 ? `━━ 第 ${k + 1} 次问 ━━\n` : ""}${(x.messages || []).map((m) => `# ${m.role}\n${textOf(m.content)}`).join("\n\n")}`).join("\n\n");
    const said = asks.map((x, k) => `${asks.length > 1 ? `━━ 第 ${k + 1} 次问 ━━\n` : ""}${x.reply || ""}${(x.calls || []).length ? `\n\n${JSON.stringify(x.calls, null, 1)}` : ""}`).join("\n\n");
    const tokens = asks.reduce((a, x) => a + (x.stats?.prompt || 0) + (x.stats?.cached || 0), 0);
    const tab = (k) => {
      aside.querySelectorAll(".tr-tabs button").forEach((b, n) => b.classList.toggle("on", n === k));
      aside.querySelector(".tr-code").textContent = k ? said : sent;
    };
    aside.querySelector(".tr-back").insertAdjacentHTML("afterend", `<div class="tr-tabs"><button type="button" data-ui="nav" class="on">发给模型的</button><button type="button" data-ui="nav">模型回的</button>${tokens ? `<small>${tokens.toLocaleString()} 词元</small>` : ""}</div>`);
    aside.querySelectorAll(".tr-tabs button").forEach((b, n) => b.addEventListener("click", () => tab(n)));
    tab(0);
  };
  aside.addEventListener("click", (e) => {
    if (e.target.closest("[data-back]")) { draw(); return; }
    const p = e.target.closest("[data-prompts]");
    if (p) { showPrompts(Number(p.dataset.prompts)); return; }
    const r = e.target.closest(".tr-row");
    if (!r || e.target.closest(".tr-more")) return;
    if (String(getSelection()).trim()) return;  // 拖着选了字（要复制）：不当成点这一行
    if (r.dataset.k !== undefined) {  // 你说的那句：跳到那一刻
      const x = tr.talk[Number(r.dataset.k)];
      if (x?.t != null) { v.currentTime = x.t; v.play(); }
      return;
    }
    const i = Number(r.dataset.i), s = tr.steps[i];
    open = open === i ? -1 : i;  // 点一下展开这一步的用时，再点收起
    if (s.t != null) { v.currentTime = s.t; v.play(); }
    draw();
  });
  aside.addEventListener("keydown", (e) => {
    const r = e.target.closest?.(".tr-row");
    if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.stopPropagation(); r.click(); }
  });
  ["timeupdate", "seeked"].forEach((t) => v.addEventListener(t, () => mark(false)));
  v.addEventListener("loadedmetadata", () => tr && ticks());
  api("GET", `/api/recordings/trace/${enc(it.id)}`).then((got) => {
    tr = got;
    draw();
    if (v.duration) ticks();
  }).catch(() => { aside.innerHTML = `<div class="tr-h">过程</div><p class="tr-none">读不到这段录像的过程记录。</p>`; });
  fitHeight();
}

// at：从第几秒开始放（图片查看器的「从这里开始播放」），不给就接着上次看到的地方
function openPlayer(it, at) {
  closeDialogs();
  let nx = nextEp(it), shelf = nx ? shelves().find((x) => x.eps && x.name === it.series) : null;
  R.open = it;
  const dlg = document.createElement("dialog");
  dlg.className = "vid-dialog play";
  // 窗口按视频自己的比例：画面铺满，竖屏视频就是窄高的窗口；拿到真实尺寸再校一次
  const fit = (w, h) => { if (w > 0 && h > 0) dlg.style.setProperty("--ar", (w / h).toFixed(4)); };
  if (it.width > 0 && it.height > 0) fit(it.width, it.height); else fit(16, 9);  // 缺一个就先按 16:9
  // 菜单里的都是命令（和助手说的走同一条）；改名是原地变输入框，存的时候才改
  const one = argsAttr({ id: it.id }), both = argsAttr({ id: it.id, kind: kindOf(it) });
  const domain = it.cut ? "edit" : it.dl ? "video" : "recording";
  dlg.innerHTML = `<div class="vid-head"><b title="${escapeHtml(fullTitle(it))}">${escapeHtml(fullTitle(it))}</b><span class="grow"></span>
      ${it.dl ? "" : `<button type="button" class="btn primary" data-command="recording.share" data-args="${one}">分享</button>`}
      ${it.loose ? "" : `<span class="vid-more-wrap"><button type="button" class="icon-btn" data-ui="toggle" data-act="more" title="更多" aria-haspopup="menu">${icon("more")}</button>
        <div class="menu vid-menu" role="menu" hidden>
          ${it.cut ? `<button type="button" role="menuitem" data-command="edit.review" data-args="${one}">核对剪了哪里</button>`
    : `${it.shots ? `<button type="button" role="menuitem" data-command="video.shots" data-args="${one}">看分镜和文字稿</button>`
      : `<button type="button" role="menuitem" data-command="video.analyse" data-args="${both}">视频分析</button>`}
          <button type="button" role="menuitem" data-command="video.autocut" data-args="${both}">自动剪辑</button>`}
          <button type="button" role="menuitem" data-command="${domain}.reveal" data-args="${one}">在文件夹中显示</button>
          ${it.dl && !it.cut ? `<button type="button" role="menuitem" data-ui="input" data-act="rename">重命名</button>` : ""}
          <button type="button" role="menuitem" data-command="${domain}.delete" data-args="${one}" class="danger">删除</button>
        </div></span>`}
      <button type="button" class="icon-btn" data-ui="close" data-act="close" title="关闭 (Esc)">${icon("x")}</button></div>
    <div class="vid-body"><div class="vid-stage"><video src="${videoUrl(it)}" autoplay playsinline></video><span class="vid-flash" hidden></span><span class="vid-resume" hidden></span></div>
    <div class="vid-bar">
      <button type="button" class="icon-btn" data-ui="view" data-act="play" title="播放 / 暂停（空格）">${icon("pause-solid")}</button>
      ${nx ? `<button type="button" class="icon-btn" data-ui="view" data-act="next" title="下一集：${escapeHtml(epName(shelf, nx))}（Shift + N）">${icon("next-solid")}</button>` : ""}
      <div class="vid-track" data-act="track"><i class="vid-fill"></i>${it.dl ? "" : marksHtml(it)}</div>
      <span class="vid-time">0:00 / ${clock(it.seconds)}</span>
      <span class="vid-rate-wrap"><button type="button" class="vid-rate" data-ui="view" data-act="rate" title="倍速（< >）" aria-haspopup="menu">1×</button>
        <div class="menu vid-menu vid-rates" role="menu" hidden>${RATES.map((r) =>
          `<button type="button" role="menuitemradio" data-ui="view" data-rate="${r}">${r}×</button>`).join("")}</div></span>
      <span class="vid-vol"><button type="button" class="icon-btn" data-ui="view" data-act="mute" title="静音（M），↑ ↓ 或在画面上滚动调音量">${icon("volume-solid")}</button>
        <span class="vid-vpop"><span class="vid-vbox"><b class="vid-vnum">100</b><span class="vid-vtrack" data-act="volume"><i></i><b></b></span></span></span></span>
      <button type="button" class="icon-btn" data-ui="view" data-act="full" title="全屏（F）">${icon("fullscreen")}</button>
    </div></div>`;
  document.body.append(dlg);
  hydrateIcons(dlg);
  if (!it.dl && !it.cut && it.trace) traceSide(dlg, it, dlg.querySelector("video"));  // 助手的录像：右边一栏它这次是怎么做的
  const v = dlg.querySelector("video"), menu = dlg.querySelector(".vid-menu:not(.vid-rates)") || document.createElement("div"), rates = dlg.querySelector(".vid-rates");
  // 倍速：选过的记住，下次打开还是这个速度
  const setRate = (r) => {
    v.playbackRate = v.defaultPlaybackRate = r;
    dlg.querySelector(".vid-rate").textContent = `${r}×`;
    rates.querySelectorAll("[data-rate]").forEach((b) => b.classList.toggle("on", Number(b.dataset.rate) === r));
    try { localStorage.setItem("cw.videoRate", String(r)); } catch {}
  };
  let saved = 1;
  try { saved = Number(localStorage.getItem("cw.videoRate")) || 1; } catch {}
  setRate(RATES.includes(saved) ? saved : 1);
  // 键盘跳转、换倍速：画面中间短暂浮出一句，按到了看得见
  const flash = dlg.querySelector(".vid-flash");
  let flashTimer = 0;
  const say = (text) => {
    flash.textContent = text;
    flash.hidden = false;
    flash.classList.remove("go"); void flash.offsetWidth; flash.classList.add("go");
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { flash.hidden = true; }, 700);
  };
  const skip = (sec) => {
    const dur = v.duration || it.seconds || 0;
    v.currentTime = Math.min(dur || Infinity, Math.max(0, v.currentTime + sec));
    say(`${sec > 0 ? "+" : "−"}${Math.abs(sec)} 秒`);
  };
  const step = (dir) => {
    const r = RATES[Math.min(RATES.length - 1, Math.max(0, RATES.indexOf(v.playbackRate) + dir))] ?? 1;
    setRate(r);
    say(`${r}×`);
  };
  // 音量：喇叭点一下静音；鼠标停在喇叭上往上弹出竖条，拖或点都行；M 静音，↑ ↓ 每次 10%，在画面上滚轮每格 5%
  const vtrack = dlg.querySelector(".vid-vtrack");
  const showVolume = () => {
    const pct = v.muted ? 0 : Math.round(v.volume * 100);
    dlg.querySelector(".vid-vnum").textContent = pct;
    vtrack.style.setProperty("--v", `${pct}%`);
    dlg.querySelector("[data-act=mute]").innerHTML = icon(pct === 0 ? "volume-off-solid" : pct < 50 ? "volume-low-solid" : "volume-solid");
    try { localStorage.setItem("cw.videoVolume", String(v.volume)); localStorage.setItem("cw.videoMuted", v.muted ? "1" : "0"); } catch {}
  };
  const setVolume = (x) => { v.volume = Math.min(1, Math.max(0, Math.round(x * 100) / 100)); v.muted = v.volume === 0; };
  const vol = savedVolume();
  v.volume = vol.v; v.muted = vol.m;
  showVolume();
  v.addEventListener("volumechange", showVolume);
  const fromPointer = (e) => { const r = vtrack.getBoundingClientRect(); setVolume((r.bottom - e.clientY) / r.height); };
  vtrack.addEventListener("pointerdown", (e) => { vtrack.setPointerCapture(e.pointerId); fromPointer(e); });
  vtrack.addEventListener("pointermove", (e) => { if (vtrack.hasPointerCapture(e.pointerId)) fromPointer(e); });
  const nudge = (dir, by = VOL_STEP) => {
    if (v.muted && dir > 0) { v.muted = false; if (!v.volume) v.volume = by; } else setVolume(v.volume + dir * by);
    say(v.muted || !v.volume ? "静音" : `音量 ${Math.round(v.volume * 100)}%`);
  };
  // 鼠标在画面上或音量条上滚：往上大、往下小（桌面播放器的做法；对话框后面的页面不用滚）。
  // 鼠标滚一格算一格；触控板一次只发一点点，攒够 WHEEL_PX 才算一格，不会一滑到底
  let wheelAcc = 0;
  const onWheel = (e) => {
    e.preventDefault();
    const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
    if (!dy) return;
    if (Math.abs(dy) >= 50) { wheelAcc = 0; nudge(dy < 0 ? 1 : -1, WHEEL_STEP); return; }
    if (Math.sign(dy) !== Math.sign(wheelAcc)) wheelAcc = 0;
    wheelAcc += dy;
    if (Math.abs(wheelAcc) < WHEEL_PX) return;
    nudge(wheelAcc < 0 ? 1 : -1, WHEEL_STEP);
    wheelAcc = 0;
  };
  v.addEventListener("wheel", onWheel, { passive: false });
  dlg.querySelector(".vid-vol").addEventListener("wheel", onWheel, { passive: false });
  const toggleMute = () => {
    if (v.muted || !v.volume) { v.muted = false; if (!v.volume) v.volume = 0.5; } else v.muted = true;
    say(v.muted ? "静音" : `音量 ${Math.round(v.volume * 100)}%`);
  };
  // 续播：打开时从上次看到的地方接着放，左下角提示几秒（能点「从头看」）；看完了的从头放
  const resume = dlg.querySelector(".vid-resume");
  let resumeTimer = 0, savedAt = 0;
  const save = () => { if (v.duration) remember(it, v.currentTime, v.duration); savedAt = v.currentTime; };
  const resumeAt = () => {
    if (at != null) { v.currentTime = Math.min(at, v.duration || at); return; }
    const w = it.loose ? null : watchOf(it);
    if (!w || w.done || w.t >= v.duration * DONE_AT) return;
    v.currentTime = w.t;
    resume.innerHTML = `已从 ${clock(w.t)} 继续<button type="button" data-ui="view" data-act="restart">从头看</button>`;
    resume.hidden = false;
    resumeTimer = setTimeout(() => { resume.hidden = true; }, 5000);
  };
  v.addEventListener("loadedmetadata", resumeAt, { once: true });
  v.addEventListener("timeupdate", () => { if (Math.abs(v.currentTime - savedAt) >= SAVE_EVERY) save(); });
  v.addEventListener("pause", save);
  v.addEventListener("ended", save);
  const sync = () => {
    const dur = v.duration || it.seconds || 0;
    dlg.querySelector(".vid-fill").style.width = `${dur ? (100 * v.currentTime / dur).toFixed(2) : 0}%`;
    dlg.querySelector(".vid-time").textContent = `${clock(v.currentTime)} / ${clock(dur)}`;
    dlg.querySelector("[data-act=play]").innerHTML = icon(v.paused ? "play-solid" : "pause-solid");
  };
  ["timeupdate", "play", "pause", "loadedmetadata"].forEach((t) => v.addEventListener(t, sync));
  v.addEventListener("loadedmetadata", () => fit(v.videoWidth, v.videoHeight));
  v.addEventListener("click", () => (v.paused ? v.play() : v.pause()));
  // 全屏：画面 + 进度条（vid-body；对话框本身不能全屏）铺满屏幕；双击画面、F 键、按钮都行，Esc 退出
  const stageBox = dlg.querySelector(".vid-body");
  const full = () => (document.fullscreenElement ? document.exitFullscreen() : stageBox.requestFullscreen())?.catch?.(() => {});
  // 下一集：就在这个播放器里换片子（不关窗口，全屏也不退出）；这一集的进度先记下，下一集接着它自己上次看到的地方
  const goNext = () => {
    if (!nx) return;
    save();
    clearTimeout(resumeTimer);
    resume.hidden = true;
    const name = epName(shelf, nx);
    it = nx; at = undefined; savedAt = 0;
    nx = nextEp(it); shelf = nx ? shelves().find((x) => x.eps && x.name === it.series) : null;
    R.open = it;
    const head = dlg.querySelector(".vid-head b");
    head.textContent = head.title = fullTitle(it);
    if (it.width > 0 && it.height > 0) fit(it.width, it.height); else fit(16, 9);
    const btn = dlg.querySelector("[data-act=next]");
    if (nx) btn.title = `下一集：${epName(shelf, nx)}（Shift + N）`; else btn.remove();
    dlg.querySelector(".vid-fill").style.width = "0%";
    dlg.querySelector(".vid-time").textContent = `0:00 / ${clock(it.seconds)}`;
    v.addEventListener("loadedmetadata", resumeAt, { once: true });
    v.src = videoUrl(it);
    v.play().catch(() => {});
    say(name);
  };
  const fullIcon = () => { dlg.querySelector("[data-act=full]").innerHTML = icon(document.fullscreenElement ? "minimize" : "fullscreen"); };
  dlg.addEventListener("fullscreenchange", fullIcon);
  v.addEventListener("dblclick", full);
  // 全屏时控制条盖在画面底部；播放中鼠标 IDLE_MS 不动，控制条和鼠标一起藏起来（同视频平台），动鼠标、点、按键再出来。
  // 暂停、鼠标在控制条上、倍速菜单开着时不藏
  const bar = dlg.querySelector(".vid-bar");
  let idleTimer = 0;
  const hideBar = () => {
    if (document.fullscreenElement !== stageBox) return;
    if (v.paused || !rates.hidden || bar.matches(":hover")) { wake(); return; }
    stageBox.classList.add("idle");
  };
  const wake = () => {
    clearTimeout(idleTimer);
    stageBox.classList.remove("idle");
    if (document.fullscreenElement === stageBox) idleTimer = setTimeout(hideBar, IDLE_MS);
  };
  ["mousemove", "pointerdown", "wheel"].forEach((t) => stageBox.addEventListener(t, wake, { passive: true }));
  ["play", "pause"].forEach((t) => v.addEventListener(t, wake));
  dlg.addEventListener("fullscreenchange", wake);
  // 按键挂在页面上：点过的按钮被藏起来后焦点会掉到页面上，挂在对话框上就收不到了
  const onKey = (e) => {
    if (!dlg.open || e.target.closest?.("input")) return;  // 在改名：键盘是打字用的
    wake();
    if (e.key === " ") { e.preventDefault(); v.paused ? v.play() : v.pause(); }
    if ((e.key === "f" || e.key === "F") && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); full(); }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "N" && e.shiftKey && nx) { e.preventDefault(); goNext(); }
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); skip(e.key === "ArrowLeft" ? -SKIP : SKIP); }
    if (e.key === "<" || e.key === ">") { e.preventDefault(); step(e.key === "<" ? -1 : 1); }
    if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); nudge(e.key === "ArrowUp" ? 1 : -1); }
    if (e.key === "m" || e.key === "M") { e.preventDefault(); toggleMute(); }
  };
  // 空格在按钮上是松开时才按下去：也拦住，免得点过的按钮被空格再按一次
  const onKeyUp = (e) => { if (dlg.open && e.key === " " && !e.target.closest?.("input")) e.preventDefault(); };
  document.addEventListener("keydown", onKey);
  document.addEventListener("keyup", onKeyUp);
  // 焦点留在画面上（同视频平台的播放器）：鼠标点按钮不把焦点拿走，按键时就不会冒出按钮、窗口的焦点框
  dlg.addEventListener("mousedown", (e) => { if (e.target.closest("button") && !e.target.closest("input")) e.preventDefault(); });
  dlg.addEventListener("close", () => {
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("keyup", onKeyUp);
    save();
    clearTimeout(resumeTimer);
    clearTimeout(idleTimer);
    if (document.fullscreenElement === stageBox) document.exitFullscreen().catch(() => {});
    dlg.remove(); R.open = null;
    render();  // 卡片上的进度条跟着更新
  });
  dlg.addEventListener("click", (e) => {
    if (backdropClick(e, dlg)) return dlg.close();
    const seek = e.target.closest("[data-seek]");
    if (seek) {
      v.currentTime = Math.max(0, Number(seek.dataset.seek) - 2);
      v.play();
      return;
    }
    const cmd = e.target.closest("[data-command]");
    if (cmd) {  // 命令由页面上的 Commands 做；要点两次的（删除）第一次点了菜单留着
      if (!cmd.dataset.confirm || cmd.dataset.armed) menu.hidden = true;
      return;
    }
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act !== "more" && clickedOutside(e, ".vid-menu")) menu.hidden = true;
    if (act !== "rate" && clickedOutside(e, ".vid-rates")) rates.hidden = true;
    if (act === "rate") rates.hidden = !rates.hidden;
    const pick = e.target.closest("[data-rate]");
    if (pick) { setRate(Number(pick.dataset.rate)); rates.hidden = true; return; }
    if (act === "more") menu.hidden = !menu.hidden;
    if (act === "play") v.paused ? v.play() : v.pause();
    if (act === "mute") toggleMute();
    if (act === "restart") { v.currentTime = 0; v.play(); resume.hidden = true; clearTimeout(resumeTimer); }
    if (act === "track") {
      const r = e.target.closest(".vid-track").getBoundingClientRect();
      v.currentTime = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (v.duration || it.seconds || 0);
    }
    if (act === "close") dlg.close();
    if (act === "next") goNext();
    if (act === "full") full();
    if (act === "rename") { menu.hidden = true; renameIn(dlg, it, v); }
  });
  dlg.showModal();
  stageBox.tabIndex = -1;  // 打开时焦点放在画面上，不落到第一个按钮（⋯）上
  stageBox.focus({ preventScroll: true });
}

// 改名：标题原地变成输入框，回车或点别处保存，Esc 取消；文件夹、文件一起改，看到哪的记录、正在放的位置都接上
function renameIn(dlg, it, v) {
  const b = dlg.querySelector(".vid-head b");
  if (!b || dlg.querySelector(".vid-rename")) return;
  const box = document.createElement("input");
  box.className = "vid-rename";
  box.value = it.title;
  box.maxLength = 200;
  b.replaceWith(box);
  box.focus();
  box.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const title = box.value.trim();
    if (save && title && title !== it.title) {
      const r = await attempt(() => api("PATCH", `/api/videos/${enc(it.id)}`, { title }));
      if (r) {
        const all = watchedAll(), old = watchKey(it);
        const at = v.currentTime, playing = !v.paused;
        Object.assign(it, { id: r.id, title: r.title });
        if (all[old]) { all[watchKey(it)] = all[old]; delete all[old]; try { localStorage.setItem(WATCH_KEY, JSON.stringify(all)); } catch {} }
        v.src = videoUrl(it);  // 文件挪了地方：接着从刚才的位置放
        v.addEventListener("loadedmetadata", () => { v.currentTime = at; if (playing) v.play(); }, { once: true });
        attempt(refreshVideos);
      }
    }
    b.textContent = it.title;
    b.title = it.title;
    box.replaceWith(b);
  };
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
  });
  box.addEventListener("blur", () => finish(true));
}

// ---------------- 分享 ----------------

const CLIPS = [["all", "整局"], ["last", "最后 30 秒"], ["highlight", "精彩时刻"]];
const QUALITY = [[720, "720p"], [1080, "1080p"]];  // 低的在左、高的在右（默认 1080p）

function openShare(it) {
  const share = { clip: "all", height: 1080, busy: false, done: null };
  const dlg = document.createElement("dialog");
  dlg.className = "vid-dialog vid-share";
  const seg = (name, list, cur) => `<div class="seg" role="radiogroup" aria-label="${name}">${list.map(([k, label]) =>
    `<button type="button" data-ui="pick" data-${name}="${k}" class="${cur === k ? "on" : ""}">${label}</button>`).join("")}</div>`;
  const draw = () => {
    dlg.innerHTML = `<div class="vid-head"><b>分享这段录像</b><span class="grow"></span>
        <button type="button" class="icon-btn" data-ui="close" data-act="close" title="关闭 (Esc)">${icon("x")}</button></div>
      <div class="vid-share-body">
        <div class="vid-stage">${it.thumb ? `<img src="${thumbUrl(it)}" alt="">` : ""}</div>
        <div class="vid-share-side">
          <label class="vid-field"><span>片段</span>${seg("clip", CLIPS, share.clip)}</label>
          <label class="vid-field"><span>清晰度</span>${seg("height", QUALITY, share.height)}</label>
          <button type="button" class="btn primary vid-go" data-command="recording.export" data-args="${argsAttr({ id: it.id, clip: share.clip, height: share.height })}" ${share.busy ? "disabled" : ""}>${share.busy ? "正在导出…" : "导出视频"}</button>
          ${share.done ? `<p class="vid-done">${icon("check")}已导出「${escapeHtml(share.done.name)}」
             <button type="button" class="linkish" data-command="recording.reveal" data-args="${argsAttr({ path: share.done.path })}">在文件夹中显示</button></p>`
            : `<small class="muted">导出到项目的导出文件夹，原录像不变</small>`}
        </div>
      </div>`;
    hydrateIcons(dlg);
  };
  draw();
  Object.assign(dlg, { share, draw });  // 「导出视频」这条命令在页面上做时要用（正在导出、导出好了）
  document.body.append(dlg);
  dlg.addEventListener("close", () => dlg.remove());
  dlg.addEventListener("click", async (e) => {
    if (backdropClick(e, dlg)) return dlg.close();
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.clip) { share.clip = b.dataset.clip; share.done = null; return draw(); }
    if (b.dataset.height) { share.height = Number(b.dataset.height); share.done = null; return draw(); }
    if (b.dataset.act === "close") dlg.close();
  });
  dlg.showModal();
}

// 导出视频：在分享窗口里点的，转圈、导好了说一声在哪；别处（助手）直接导
Commands.on("recording.export", async (args, el) => {
  const dlg = el?.closest(".vid-share");
  if (!dlg) return Commands.server("recording.export", args);
  if (dlg.share.busy) return "";
  dlg.share.busy = true;
  dlg.draw();
  try { dlg.share.done = (await Commands.call("recording.export", args)).data; } catch (err) { toast(err.message, true); }
  dlg.share.busy = false;
  dlg.draw();
  return "";
});

function closeDialogs() {
  $$("dialog.vid-dialog").forEach((d) => d.open && d.close());
}

// ---------------- 事件 ----------------

$("#vid-main").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  const act = b?.dataset.act;
  if (b?.dataset.command) return;  // 命令由 Commands 做
  if (act === "dl-open") return openPop(!R.pop);
  if (spaceClick(act)) return;
  const pickBox = e.target.closest("[data-pick-id]");
  if (pickBox) {
    const q = R.queue.find((x) => x.id === pickBox.dataset.pickId);
    if (!q) return;
    const got = PickList.click(e, pickData(q), pickOf(q));
    if (got === "go") return attempt(() => PickList.send(q.id, pickData(q), pickOf(q)));
    if (got) { R.picks[q.id] = got; renderPop(false); }
    return;
  }
  if (act === "series-back") { R.series = ""; return render(); }
  const sb = e.target.closest("[data-series]");
  if (sb) { R.series = sb.dataset.series; render(); return scrollTo({ top: 0 }); }
  const g = e.target.closest("[data-tag]");
  if (g) { R.tag = g.dataset.tag; return render(); }
});

$("#vid-main").addEventListener("input", (e) => { if (e.target.id === "dl-text") R.draft = e.target.value; });
$("#vid-main").addEventListener("keydown", (e) => {
  if (e.target.id === "dl-text" && e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    Commands.run("video.download", {}).catch((err) => toast(err.message, true));
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("dialog[open]") || document.querySelector(".va-lb")) return;
  if (R.pop) openPop(false);
  else if (R.series) { R.series = ""; render(); }  // 剧里：Esc 回到列表
});
document.addEventListener("click", (e) => { if (R.pop && clickedOutside(e, ".dl-wrap")) openPop(false); });

connectEvents((ev) => {
  if (ev.type === "settings") { Settings.applyRemote(ev); attempt(load); }
  if (ev.type === "recording_saved") attempt(load);
  if (ev.type === "video_queue") attempt(refreshVideos);
  if (ev.type === "edits") attempt(load);  // 助手剪好了一个：「剪好的视频」里马上有
});

Commands.on("page.tour", () => {
  toast("右上角「下载视频」贴链接就能下；点一个视频就能播放，录像还能分享带水印的片段", "info");
  return "在页面上提示了怎么用";
});

// 从某个视频文件夹的某一秒开始放：图片查看器在视频页直接发事件，在别的页面跳过来带 ?play=文件夹&t=秒
function playFolder(folder, at) {
  const it = R.videos.find((x) => x.id.startsWith(`${folder}/`));
  if (it) openPlayer(it, at); else toast("这个视频不在视频库里了，可能已经删掉", true);
}
addEventListener("cw:play", (e) => playFolder(e.detail.folder, e.detail.at));
// 剪好的视频：切到「剪好的视频」标签并打开它（聊天卡片的「看剪后的」在视频页直接发事件，别的页面跳过来带 ?edit=）
function playEdit(id) {
  R.tab = "cut";
  try { localStorage.setItem("cw.videoTab", "cut"); } catch { /* 记不住就算了 */ }
  render();
  const it = R.edits.find((x) => x.id === id);
  if (it) openPlayer(it, 0); else toast("这个剪好的视频不在了，可能已经删掉", true);
}
addEventListener("cw:play-edit", (e) => attempt(async () => { await load(); playEdit(e.detail.id); }));
addEventListener("cw:play-video", (e) => attempt(async () => {  // 聊天卡片里点了下载的视频的封面
  await load();
  const it = R.videos.find((x) => x.id === e.detail.id);
  if (it) openPlayer(it); else toast("这个视频不在了，可能已经删掉", true);
}));

attempt(async () => {
  await load();
  const q = new URLSearchParams(location.search);
  if (["dl", "rec", "cut"].includes(q.get("tab"))) {  // 别处点「去视频页看」：直接到那个标签（不管上次停在哪个）
    R.tab = q.get("tab");
    try { localStorage.setItem("cw.videoTab", R.tab); } catch { /* 记不住就算了 */ }
    history.replaceState(null, "", location.pathname);
    render();
  }
  if (q.has("clean")) {  // 助手提醒磁盘快满，点了气泡过来：直接挑几个删
    history.replaceState(null, "", location.pathname);
    pickToDelete();
    return;
  }
  if (q.has("open")) {  // 审核那条、聊天预览卡上点了配的视频：打开视频页这一栏里的它
    history.replaceState(null, "", location.pathname);
    const tab = q.get("tab") || "dl", id = q.get("open");
    const it = (tab === "cut" ? R.edits : tab === "rec" ? R.items : R.videos).find((x) => x.id === id);
    if (it) openPlayer(it); else toast("这个视频不在了，可能已经删掉", true);
    return;
  }
  if (q.has("review")) {  // 配的是你自己加上来的视频（不在视频库里）：一样用这个播放器放
    history.replaceState(null, "", location.pathname);
    openPlayer({ id: `review/${q.get("review")}/${q.get("n")}`, dl: true, loose: true, title: "配的视频",
      src: `/api/review/${encodeURIComponent(q.get("review"))}/file?of=media&n=${Number(q.get("n")) || 0}` });
    return;
  }
  if (q.has("edit")) {  // 聊天里自动剪辑卡片的「看剪后的」：切到「剪好的视频」并打开它
    history.replaceState(null, "", location.pathname);
    playEdit(q.get("edit"));
    return;
  }
  if (!q.has("play")) return;
  history.replaceState(null, "", location.pathname);
  playFolder(q.get("play"), Number(q.get("t")) || 0);
});
