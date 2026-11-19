// 视频页：上面「下载的视频」（右上角「下载视频」贴一个链接，回车就下），下面「助手的录像」（游戏一局一个，别的帮手一件事一个；
// 按日期分组、按帮手筛选）。点卡片是播放器：录像能分享（选片段和清晰度，导出到导出文件夹）、在文件夹中显示、删除，自带右上角水印；
// 下载的视频能在文件夹中显示、删除。文件都在项目的 user_data 里（videos/、recordings/、exports/）。
"use strict";

const R = { items: [], games: [], keepDays: 7, enabled: true, game: "", open: null,
            videos: [], queue: [], pop: false, failed: new Set() };

const enc = (id) => id.split("/").map(encodeURIComponent).join("/");
const videoUrl = (it) => (it.dl ? `/api/videos/file/${enc(it.id)}` : `/api/recordings/video/${enc(it.id)}`);
const thumbUrl = (it) => (it.dl ? `/api/videos/thumb/${enc(it.id)}` : `/api/recordings/thumb/${enc(it.id)}`);
const ACTIVE = new Set(["queued", "running", "choose"]);

const clock = (sec) => clockText(Math.round(sec || 0));

function size(bytes) {
  const mb = (bytes || 0) / 1048576;
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : mb >= 1 ? `${Math.round(mb)} MB` : `${Math.max(1, Math.round((bytes || 0) / 1024))} KB`;
}

const totalSize = (list) => size(list.reduce((n, it) => n + (it.bytes || 0), 0));
// 清晰度按标准档位说（视频平台的叫法）：取短边和「长边 × 9/16」里大的那个，再归到最近的档位。
// 竖屏 1080×1920 是 1080p；宽银幕 1280×590 按宽度算是 720p，不是 590p
const TIERS = [144, 240, 360, 480, 720, 1080, 1440, 2160, 4320];
const resOf = (it) => {
  const w = it.width || 0, h = it.height || 0;
  const line = Math.max(Math.min(w || h, h || w), Math.max(w, h) * 9 / 16);
  if (!line) return "";
  const tier = TIERS.reduce((best, t) => (Math.abs(t - line) < Math.abs(best - line) ? t : best));
  return `${tier}p`;
};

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
  const [r, v] = await Promise.all([api("GET", "/api/recordings"), api("GET", "/api/videos")]);
  Object.assign(R, { items: r.items, games: r.games, keepDays: r.keep_days, enabled: r.enabled,
                     videos: v.items.map((x) => ({ ...x, dl: true })) });
  takeQueue(v.queue);
  if (R.game && !R.games.includes(R.game)) R.game = "";
  render();
}

// 卡片：清晰度是缩略图右上角的角标、时长在右下角；下面一行左边时间、右边大小
function card(it, title) {
  const res = resOf(it), part = watchedPart(it);
  return `<button type="button" class="vid-card" data-open="${escapeHtml(it.id)}" data-dl="${it.dl ? 1 : ""}">
      <span class="vid-thumb">${it.thumb ? `<img src="${thumbUrl(it)}" alt="" loading="lazy">` : ""}
        ${res ? `<span class="vid-res">${res}</span>` : ""}<span class="vid-dur">${clock(it.seconds)}</span>${part ? `<span class="vid-prog"><i style="width:${(part * 100).toFixed(1)}%"></i></span>` : ""}</span>
      <span class="vid-meta"><b title="${escapeHtml(title)}">${escapeHtml(title)}</b><span class="vid-line"><span>${whenOf(it)}</span><span class="vid-size">${size(it.bytes)}</span></span></span>
    </button>`;
}

function render() {
  const shown = R.items.filter((it) => !R.game || it.game === R.game);
  const days = [...new Set(shown.map((it) => it.day))];
  const chips = R.games.length > 1 ? `<div class="vid-filter" role="radiogroup" aria-label="按帮手筛选">
      ${["", ...R.games].map((g) => `<button type="button" data-game="${escapeHtml(g)}" class="${R.game === g ? "on" : ""}">${g ? escapeHtml(g) : "全部"}</button>`).join("")}
    </div>` : "";
  const empty = `<div class="vid-empty">${icon("video")}<b>还没有视频</b>
      <p class="muted">${R.enabled ? "点右上角「下载视频」贴个链接；助手干活时也会自动录下来" : "点右上角「下载视频」贴个链接；自动录像关着，在 设置 › 录像与直播 里打开"}</p></div>`;
  const downloads = R.videos.length ? `<div class="vid-sec"><h2>下载的视频</h2><small>${R.videos.length} 个 · ${totalSize(R.videos)}</small></div>
      <div class="vid-grid">${R.videos.map((it) => card(it, it.title)).join("")}</div>` : "";
  const recordings = R.items.length ? `<div class="vid-sec"><h2>助手的录像</h2><small>保留 ${R.keepDays} 天 · 共 ${totalSize(R.items)}</small></div>
      ${chips}
      ${days.map((day) => `<section class="vid-day"><h3>${dayLabel(day)}</h3><div class="vid-grid">
        ${shown.filter((it) => it.day === day).map((it) => card(it, R.games.length > 1 && !R.game ? fullTitle(it) : titleOf(it))).join("")}
      </div></section>`).join("")}` : "";
  $("#vid-main").innerHTML = `<div class="apps-inner">
    <div class="apps-head"><div><h1>视频</h1><p class="muted">下载的视频和助手干活的录像</p></div><span class="grow"></span>
      <span class="dl-wrap"><button type="button" class="btn primary dl-open" data-act="dl-open">${dlFace()}<span class="dl-fill" aria-hidden="true">${dlFace()}</span></button>
        <div class="dl-pop" id="dl-pop" ${R.pop ? "" : "hidden"}></div></span></div>
    ${downloads || recordings ? downloads + recordings : empty}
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
  let going = active.length > 0, p = total ? Math.min(1, sized.reduce((n, q) => n + q.got, 0) / total) : 0;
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

function takeQueue(queue) {
  for (const q of queue) {  // 这一批里新失败的：说一声（弹窗关着也知道）
    if (q.status === "failed" && !R.failed.has(q.id)) { R.failed.add(q.id); toast(`${q.name}：${q.error}`, true); }
  }
  R.queue = queue;
  for (const q of queue) {  // 在这里贴的链接，网页里有好几个视频：弹窗关着也打开，让你挑（助手下的在聊天里挑）
    if (q.status !== "choose" || q.by === "assistant" || (R.asked ||= new Set()).has(q.id)) continue;
    R.asked.add(q.id);
    if (!R.pop) setTimeout(() => openPop(true), 0);
  }
}

// 网页里有好几个视频、等你挑：这一项换成勾选列表（默认勾上第一个，最长的那个）
function pickOf(q) { return (R.picks ||= {})[q.id] ||= new Set([0]); }
const pickData = (q) => ({ title: q.page_title, page: q.url, items: q.choices });

function statusRow(q) {
  if (q.status === "choose") return `<div class="dl-pick" data-pick-id="${q.id}">${PickList.html(pickData(q), pickOf(q))}</div>`;
  const pct = q.total ? Math.floor((100 * q.got) / q.total) : 0;
  const eta = q.speed > 0 && q.total ? Math.max(1, Math.round((q.total - q.got) / q.speed)) : 0;
  const st = q.status === "done" ? `<span class="dl-st ok">${icon("check")}</span>`
    : q.status === "running" ? `<span class="dl-st ring" style="--p:${pct}%"><span>${pct}%</span></span>`
    : q.status === "failed" ? `<span class="dl-st bad">${icon("alert")}</span>`
    : q.status === "stopped" ? `<span class="dl-st wait">${icon("stop")}</span>`
    : `<span class="dl-st wait">${icon("clock")}</span>`;
  const who = q.by === "assistant" ? "助手下的" : "";  // 在聊天里叫助手下的：这里一样看得到、停得了
  const sub = q.status === "done" ? [who, q.host, clock(q.seconds), q.height ? `${q.height}p` : ""]
    : q.status === "running" ? [who, q.host, q.total ? `${size(q.got)} / ${size(q.total)}` : q.got ? size(q.got) : q.stage || "连接中", eta ? `还要 ${eta < 60 ? `${eta} 秒` : `${Math.round(eta / 60)} 分钟`}` : ""]
    : q.status === "failed" ? [q.error] : q.status === "stopped" ? [who, q.host, "已停下"] : [who, q.host, "排队中"];
  const act = ACTIVE.has(q.status) ? `<button type="button" class="dl-act" data-stop="${q.id}" title="${q.status === "running" ? "停下" : "移除"}">${icon(q.status === "running" ? "stop" : "x")}</button>`
    : q.status === "done" ? `<button type="button" class="dl-act" data-reveal="${escapeHtml(q.file)}" title="在文件夹中显示">${icon("folder")}</button>` : "";
  return `<div class="dl-it"><span class="dl-lead">${st}</span><div class="dl-n"><b title="${escapeHtml(q.url)}">${escapeHtml(q.name)}</b>
      <small>${escapeHtml(sub.filter(Boolean).join(" · "))}</small></div>${act ? `<div class="dl-acts">${act}</div>` : ""}${q.status === "done" ? `<span class="dl-ok">下好了</span>` : ""}</div>`;
}

function recentRow(it) {
  const lead = it.thumb ? `<img class="dl-thumb" src="${thumbUrl(it)}" alt="">` : `<span class="dl-thumb" style="background:hsl(${hueOf(it.title)} 55% 45%)">${escapeHtml(it.title.slice(0, 1))}</span>`;
  let host = "";
  try { host = it.url ? new URL(it.url).hostname : ""; } catch { host = ""; }
  return `<div class="dl-it"><span class="dl-lead">${lead}</span><div class="dl-n"><b>${escapeHtml(it.title)}</b>
      <small>${escapeHtml([host, whenOf(it)].filter(Boolean).join(" · "))}</small></div>
    <div class="dl-acts">${it.url ? `<button type="button" class="dl-act" data-again="${escapeHtml(it.url)}" title="再下一次">${icon("refresh")}</button>` : ""}
      <button type="button" class="dl-act" data-reveal="${escapeHtml(it.id)}" title="在文件夹中显示">${icon("folder")}</button></div></div>`;
}

// 弹窗分两块：上面输入框（重画页面时不动，打到一半的字不丢），下面列表（正在下的这一批，或最近下过的）
function renderPop(full) {
  const pop = $("#dl-pop");
  if (!pop) return;
  pop.hidden = !R.pop;
  if (full || !pop.querySelector(".dl-list")) {
    const draft = R.draft || "";
    pop.innerHTML = `<div class="dl-in">${icon("link")}<input id="dl-text" type="text" placeholder="粘贴视频链接，回车就下" spellcheck="false" autocomplete="off" value="${escapeHtml(draft)}">
        <button type="button" class="dl-go" data-act="dl-go" title="下载">${icon("download")}</button></div>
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
        <button type="button" class="linkish" data-act="dl-stop-all">全部停下</button></div>` : "";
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
  if (!urls.length) return toast("先贴一个视频链接", true);
  const r = await attempt(() => api("POST", "/api/videos/download", { urls }));
  if (!r) return;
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
    if (R.videos.map((x) => x.id + x.shots).join("|") !== before) render(); else renderPop(false);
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
    `<button type="button" class="vid-mark" style="left:${(100 * m.t / it.seconds).toFixed(2)}%"
       data-seek="${m.t}" title="${escapeHtml(`${clock(m.t)} ${m.text || ""}`)}"></button>`).join("")}</div>`;
}

// 看到哪（视频平台的续播）：每个视频一条 {t 看到第几秒, d 总长, at}，存在这个浏览器里。
// 看了不到 MIN_WATCH 秒不记；看到 DONE_AT 以后算看完（卡片满条，下次从头放）
const WATCH_KEY = "cw.watch", MIN_WATCH = 10, DONE_AT = 0.95, WATCH_MAX = 500, SAVE_EVERY = 5;
const watchKey = (it) => `${it.dl ? "v" : "r"}:${it.id}`;
function watchedAll() {
  try { return JSON.parse(localStorage.getItem(WATCH_KEY)) || {}; } catch { return {}; }
}
// 视频搬进各自的文件夹以前，编号只是文件名：以前看到哪的记录照样认
const watchOf = (it) => { const all = watchedAll(); return all[watchKey(it)] || (it.dl && all[`v:${it.id.split("/").pop()}`]) || null; };
function remember(it, t, d) {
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

function openPlayer(it) {
  closeDialogs();
  R.open = it;
  const dlg = document.createElement("dialog");
  dlg.className = "vid-dialog play";
  // 窗口按视频自己的比例：画面铺满，竖屏视频就是窄高的窗口；拿到真实尺寸再校一次
  const fit = (w, h) => { if (w > 0 && h > 0) dlg.style.setProperty("--ar", (w / h).toFixed(4)); };
  if (it.width > 0 && it.height > 0) fit(it.width, it.height); else fit(16, 9);  // 缺一个就先按 16:9
  dlg.innerHTML = `<div class="vid-head"><b title="${escapeHtml(fullTitle(it))}">${escapeHtml(fullTitle(it))}</b><span class="grow"></span>
      ${it.dl ? "" : `<button type="button" class="btn primary" data-act="share">分享</button>`}
      <span class="vid-more-wrap"><button type="button" class="icon-btn" data-act="more" title="更多" aria-haspopup="menu">${icon("more")}</button>
        <div class="menu vid-menu" role="menu" hidden>
          <button type="button" role="menuitem" data-act="reveal">在文件夹中显示</button>
          ${it.dl ? `<button type="button" role="menuitem" data-act="rename">重命名</button>` : ""}
          <button type="button" role="menuitem" data-act="delete" class="danger">删除</button>
        </div></span>
      <button type="button" class="icon-btn" data-act="close" title="关闭 (Esc)">${icon("x")}</button></div>
    <div class="vid-body"><div class="vid-stage"><video src="${videoUrl(it)}" autoplay playsinline></video><span class="vid-flash" hidden></span><span class="vid-resume" hidden></span></div>
    <div class="vid-bar">
      <button type="button" class="icon-btn" data-act="play" title="播放 / 暂停（空格）">${icon("pause")}</button>
      <div class="vid-track" data-act="track"><i class="vid-fill"></i>${it.dl ? "" : marksHtml(it)}</div>
      <span class="vid-time">0:00 / ${clock(it.seconds)}</span>
      <span class="vid-rate-wrap"><button type="button" class="vid-rate" data-act="rate" title="倍速（< >）" aria-haspopup="menu">1×</button>
        <div class="menu vid-menu vid-rates" role="menu" hidden>${RATES.map((r) =>
          `<button type="button" role="menuitemradio" data-rate="${r}">${r}×</button>`).join("")}</div></span>
      <span class="vid-vol"><button type="button" class="icon-btn" data-act="mute" title="静音（M），↑ ↓ 或在画面上滚动调音量">${icon("volume")}</button>
        <span class="vid-vpop"><span class="vid-vbox"><b class="vid-vnum">100</b><span class="vid-vtrack" data-act="volume"><i></i><b></b></span></span></span></span>
      <button type="button" class="icon-btn" data-act="full" title="全屏（F）">${icon("fullscreen")}</button>
    </div></div>`;
  document.body.append(dlg);
  hydrateIcons(dlg);
  const v = dlg.querySelector("video"), menu = dlg.querySelector(".vid-menu"), rates = dlg.querySelector(".vid-rates");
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
    dlg.querySelector("[data-act=mute]").innerHTML = icon(pct === 0 ? "volume-off" : pct < 50 ? "volume-low" : "volume");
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
  v.addEventListener("loadedmetadata", () => {
    const w = watchOf(it);
    if (!w || w.done || w.t >= v.duration * DONE_AT) return;
    v.currentTime = w.t;
    resume.innerHTML = `已从 ${clock(w.t)} 继续<button type="button" data-act="restart">从头看</button>`;
    resume.hidden = false;
    resumeTimer = setTimeout(() => { resume.hidden = true; }, 5000);
  }, { once: true });
  v.addEventListener("timeupdate", () => { if (Math.abs(v.currentTime - savedAt) >= SAVE_EVERY) save(); });
  v.addEventListener("pause", save);
  v.addEventListener("ended", save);
  const sync = () => {
    const dur = v.duration || it.seconds || 0;
    dlg.querySelector(".vid-fill").style.width = `${dur ? (100 * v.currentTime / dur).toFixed(2) : 0}%`;
    dlg.querySelector(".vid-time").textContent = `${clock(v.currentTime)} / ${clock(dur)}`;
    dlg.querySelector("[data-act=play]").innerHTML = icon(v.paused ? "play" : "pause");
  };
  ["timeupdate", "play", "pause", "loadedmetadata"].forEach((t) => v.addEventListener(t, sync));
  v.addEventListener("loadedmetadata", () => fit(v.videoWidth, v.videoHeight));
  v.addEventListener("click", () => (v.paused ? v.play() : v.pause()));
  // 全屏：画面 + 进度条（vid-body；对话框本身不能全屏）铺满屏幕；双击画面、F 键、按钮都行，Esc 退出
  const stageBox = dlg.querySelector(".vid-body");
  const full = () => (document.fullscreenElement ? document.exitFullscreen() : stageBox.requestFullscreen())?.catch?.(() => {});
  const fullIcon = () => { dlg.querySelector("[data-act=full]").innerHTML = icon(document.fullscreenElement ? "minimize" : "fullscreen"); };
  dlg.addEventListener("fullscreenchange", fullIcon);
  v.addEventListener("dblclick", full);
  // 按键挂在页面上：点过的按钮被藏起来后焦点会掉到页面上，挂在对话框上就收不到了
  const onKey = (e) => {
    if (!dlg.open || e.target.closest?.("input")) return;  // 在改名：键盘是打字用的
    if (e.key === " ") { e.preventDefault(); v.paused ? v.play() : v.pause(); }
    if ((e.key === "f" || e.key === "F") && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); full(); }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); skip(e.key === "ArrowLeft" ? -SKIP : SKIP); }
    if (e.key === "<" || e.key === ">") { e.preventDefault(); step(e.key === "<" ? -1 : 1); }
    if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); nudge(e.key === "ArrowUp" ? 1 : -1); }
    if (e.key === "m" || e.key === "M") { e.preventDefault(); toggleMute(); }
  };
  document.addEventListener("keydown", onKey);
  dlg.addEventListener("close", () => {
    document.removeEventListener("keydown", onKey);
    save();
    clearTimeout(resumeTimer);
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
    if (act === "full") full();
    if (act === "share") { dlg.close(); openShare(it); }
    const base = it.dl ? "/api/videos" : "/api/recordings";
    if (act === "reveal") { menu.hidden = true; attempt(() => api("POST", `${base}/reveal`, { id: it.id })); }
    if (act === "rename") { menu.hidden = true; renameIn(dlg, it, v); }
    if (act === "delete") confirmClick(e.target.closest("button"), "确认删除？", async () => {
      await attempt(() => api("DELETE", `${base}/${enc(it.id)}`));
      dlg.close();
      toast(it.dl ? "已删除这个视频" : "已删除这段录像");
      attempt(load);
    });
  });
  dlg.showModal();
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
    `<button type="button" data-${name}="${k}" class="${cur === k ? "on" : ""}">${label}</button>`).join("")}</div>`;
  const draw = () => {
    dlg.innerHTML = `<div class="vid-head"><b>分享这段录像</b><span class="grow"></span>
        <button type="button" class="icon-btn" data-act="close" title="关闭 (Esc)">${icon("x")}</button></div>
      <div class="vid-share-body">
        <div class="vid-stage">${it.thumb ? `<img src="${thumbUrl(it)}" alt="">` : ""}</div>
        <div class="vid-share-side">
          <label class="vid-field"><span>片段</span>${seg("clip", CLIPS, share.clip)}</label>
          <label class="vid-field"><span>清晰度</span>${seg("height", QUALITY, share.height)}</label>
          <button type="button" class="btn primary vid-go" data-act="export" ${share.busy ? "disabled" : ""}>${share.busy ? "正在导出…" : "导出视频"}</button>
          ${share.done ? `<p class="vid-done">${icon("check")}已导出「${escapeHtml(share.done.name)}」
             <button type="button" class="linkish" data-act="show">在文件夹中显示</button></p>`
            : `<small class="muted">导出到项目的导出文件夹，原录像不变</small>`}
        </div>
      </div>`;
    hydrateIcons(dlg);
  };
  draw();
  document.body.append(dlg);
  dlg.addEventListener("close", () => dlg.remove());
  dlg.addEventListener("click", async (e) => {
    if (backdropClick(e, dlg)) return dlg.close();
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.clip) { share.clip = b.dataset.clip; share.done = null; return draw(); }
    if (b.dataset.height) { share.height = Number(b.dataset.height); share.done = null; return draw(); }
    const act = b.dataset.act;
    if (act === "close") dlg.close();
    if (act === "show" && share.done) attempt(() => api("POST", "/api/recordings/reveal-file", { path: share.done.path }));
    if (act === "export" && !share.busy) {
      share.busy = true;
      draw();
      try {
        share.done = await api("POST", "/api/recordings/export", { id: it.id, clip: share.clip, height: share.height });
      } catch (err) {
        toast(err.message, true);
      }
      share.busy = false;
      draw();
    }
  });
  dlg.showModal();
}

function closeDialogs() {
  $$("dialog.vid-dialog").forEach((d) => d.open && d.close());
}

// ---------------- 事件 ----------------

$("#vid-main").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  const act = b?.dataset.act;
  if (act === "dl-open") return openPop(!R.pop);
  const pickBox = e.target.closest("[data-pick-id]");
  if (pickBox) {
    const q = R.queue.find((x) => x.id === pickBox.dataset.pickId);
    if (!q) return;
    const got = PickList.click(e, pickData(q), pickOf(q));
    if (got === "go") return attempt(() => PickList.send(q.id, pickData(q), pickOf(q)));
    if (got) { R.picks[q.id] = got; renderPop(false); }
    return;
  }
  if (act === "dl-go") return startDownload(oneLink($("#dl-text")?.value));
  if (act === "dl-stop-all") return attempt(() => api("POST", "/api/videos/stop", {}));
  if (b?.dataset.stop) return attempt(() => api("POST", "/api/videos/stop", { id: b.dataset.stop }));
  if (b?.dataset.again) return startDownload([b.dataset.again]);
  if (b?.dataset.reveal) return attempt(() => api("POST", "/api/videos/reveal", { id: b.dataset.reveal }));
  const g = e.target.closest("[data-game]");
  if (g) { R.game = g.dataset.game; return render(); }
  const card = e.target.closest("[data-open]");
  if (card) {
    const it = (card.dataset.dl ? R.videos : R.items).find((x) => x.id === card.dataset.open);
    if (it) openPlayer(it);
  }
});

$("#vid-main").addEventListener("input", (e) => { if (e.target.id === "dl-text") R.draft = e.target.value; });
$("#vid-main").addEventListener("keydown", (e) => {
  if (e.target.id === "dl-text" && e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    startDownload(oneLink(e.target.value));
  }
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && R.pop && !$("dialog[open]")) openPop(false); });
document.addEventListener("click", (e) => { if (R.pop && clickedOutside(e, ".dl-wrap")) openPop(false); });

connectEvents((ev) => {
  if (ev.type === "settings") { Settings.applyRemote(ev); attempt(load); }
  if (ev.type === "recording_saved") attempt(load);
  if (ev.type === "video_queue") attempt(refreshVideos);
});

$("#btn-tour").addEventListener("click", () => toast("右上角「下载视频」贴链接就能下；点一个视频就能播放，录像还能分享带水印的片段", "info"));

attempt(load);
