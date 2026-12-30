// 手机上看视频：视频库（按剧收成一条）、聊天里的视频卡片、竖屏播放页。文件都在电脑上，边下边放；能存到手机
import { place } from "../chain.js";
import { start } from "../composer.js";
import { el, esc } from "../core.js";
import { playerGestures } from "./gestures.js";
import { followSaves, isKept, saveButton, savingPct } from "./save.js";
import { computerShort, pushLayer, shell } from "./shell.js";

const LIST = { items: [], queue: [] };
const enc = (id) => id.split("/").map(encodeURIComponent).join("/");
const thumbOf = (it) => `/api/videos/thumb/${enc(it.id)}${it.cover_at ? `?v=${it.cover_at}` : ""}`;
const clock = (s) => {
  const t = Math.max(0, Math.floor(s || 0)), h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}` : `${m}:${String(t % 60).padStart(2, "0")}`;
};
const TIERS = [4320, 2160, 1440, 1080, 720, 480, 360, 240];
function tier(it) {  // 标准档位：和视频页的角标一样
  const a = Math.min(it.width || 0, it.height || 0), b = Math.max(it.width || 0, it.height || 0);
  if (!a) return "";
  const p = Math.max(a, b * 9 / 16);
  return `${TIERS.reduce((x, y) => (Math.abs(y - p) < Math.abs(x - p) ? y : x))}p`;
}
const load = async () => {
  try { Object.assign(LIST, await api("GET", "/api/videos")); handOver(); } catch { /* 没连上：用上次的 */ }
  return LIST;
};
export function videoCount(fresh) { return fresh ? load() : LIST.items.length; }
const BUSY = new Set(["queued", "running"]);
const pctOf = (q) => (q.total > 0 ? Math.min(100, Math.floor(q.got * 100 / q.total)) : null);
export function going() {  // 正在下几个、总进度
  const on = LIST.queue.filter((q) => BUSY.has(q.status));
  const pct = on.map(pctOf).filter((p) => p != null);
  return { n: on.length, pct: pct.length ? Math.round(pct.reduce((a, b) => a + b, 0) / on.length) : null };
}

// 看到哪了：和电脑上的视频页同一种记法；这台手机自己记一份，电脑那边也有一份（it.watch），取新的
const KEY = "cw.watch", MIN_WATCH = 10, DONE_AT = .95;
const watched = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
const localOf = (it, all = watched()) => all[`${it.edit ? "c" : "v"}:${it.id}`];
const watchOf = (it, all) => WatchTracker.newest(localOf(it, all), it.watch, MIN_WATCH);
let handed = false;
function handOver() {  // 这台手机以前记的交给电脑，打开后一次
  if (handed || !LIST.items.length) return;
  handed = true;
  const all = watched();
  WatchTracker.handOver(LIST.items.map((it) => ({ kind: "dl", id: it.id, local: localOf(it, all), server: it.watch })), MIN_WATCH);
}
function remember(key, t, d, server) {
  const all = watched();
  if (!(d > 0) || (t < MIN_WATCH && !server)) delete all[key];
  else all[key] = { t: Math.round(t), d: Math.round(d), done: t >= d * DONE_AT, at: Date.now() };
  try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* 存不下：下次从头放 */ }
}

// ---------- 聊天里的视频卡片 ----------
const CARDS = 4;  // 一次下了很多集：只摆最后几张，其余去视频页看
export async function phoneVideos(c, run) {
  const folders = [...new Set((c.items || []).filter((r) => r.kind === "video" && r.status === "done" && r.play).map((r) => r.play))];
  if (!folders.length || run.phoneVideos) return;
  run.phoneVideos = true;
  const box = el(`<div class="ph-vids"></div>`);
  place(box, run);
  if (!LIST.items.length) await (loading ||= load());
  let items = folders.map((f) => LIST.items.find((it) => folderOf(it) === f)).filter(Boolean);
  if (items.length < folders.length) { await load(); items = folders.map((f) => LIST.items.find((it) => folderOf(it) === f)).filter(Boolean); }
  if (!items.length) return box.remove();  // 已经删掉了
  for (const it of items.slice(-CARDS)) box.append(videoCard(it));
  if (items.length > CARDS) {
    const more = el(`<button type="button" class="ph-more" data-ui="nav">一共 ${items.length} 个，去视频里看</button>`);
    more.addEventListener("click", openVideos);
    box.append(more);
  }
}
export async function phoneMoved(ev) {  // 视频改了名、换了文件夹：聊天里的这张卡片换成新的
  const old = [...document.querySelectorAll(".ph-vid")].filter((n) => n.folder === ev.from);
  if (!old.length) return;
  await load();
  const it = LIST.items.find((x) => folderOf(x) === ev.to);
  if (it) old.forEach((n) => n.replaceWith(videoCard(it)));
}
let loading = null;
const folderOf = (it) => it.id.slice(0, it.id.lastIndexOf("/"));
function videoCard(it) {
  const n = el(`<article class="ph-vid"><button type="button" class="ph-pic" data-ui="view" data-play aria-label="播放">${it.thumb ? `<img alt="" loading="lazy" src="${thumbOf(it)}">` : ""}<i>${icon("play-solid")}</i>${
    tier(it) ? `<em class="t">${tier(it)}</em>` : ""}${it.seconds ? `<em>${clock(it.seconds)}</em>` : ""}</button>
    <b>${esc(it.title)}</b><small>${fileSize(it.bytes)} · 存在 ${computerShort()} 上</small>
    <div><button type="button" class="pri" data-ui="view" data-play>${icon("play-solid")}在手机上看</button><button type="button" data-ui="view" data-save>${icon("download")}存到手机</button></div></article>`);
  n.folder = folderOf(it);
  n.querySelectorAll("[data-play]").forEach((b) => b.addEventListener("click", () => openPlayer(it)));
  saveButton(n.querySelector("[data-save]"), () => fileFor(it));
  return n;
}

// ---------- 视频库 ----------
function shelves() {
  const out = [], seen = new Map();
  for (const it of LIST.items) {
    if (!it.series) { out.push({ it }); continue; }
    let s = seen.get(it.series);
    if (!s) { seen.set(it.series, s = { title: it.series_title || it.series, eps: [] }); out.push(s); }
    s.eps.push(it);
  }
  for (const s of seen.values()) s.eps.sort((a, b) => a.ep - b.ep);
  return out;
}
export async function openVideos() {
  const page = el(`<section class="ph-page"><header><button type="button" data-ui="close" data-x aria-label="返回">${icon("back")}</button><b>视频</b></header><div class="ph-scroll"></div></section>`);
  const list = page.querySelector(".ph-scroll");
  let tick = 0;
  const close = () => { clearInterval(tick); page.remove(); };
  const drop = pushLayer(close);
  page.querySelector("[data-x]").addEventListener("click", () => { drop(); close(); });
  let rows = [], last = "";
  const draw = () => {
    rows = shelves();
    const html = LIST.queue.filter((q) => BUSY.has(q.status)).map((q) => `<div class="ph-row going" style="--p:${pctOf(q) || 0}%"><span class="ph-th">${icon("download")}</span><span><b>${esc(q.name || q.host)}</b><small>${q.status === "queued" ? "排队中" : `正在下${pctOf(q) == null ? "" : ` · ${pctOf(q)}%`}`}</small></span></div>`).join("")
      + rows.map((r, i) => {
        const it = r.it || latest(r.eps);
        return `<button type="button" class="ph-row" data-ui="view" data-i="${i}"><span class="ph-th">${it.thumb ? `<img alt="" loading="lazy" src="${thumbOf(it)}">` : icon("video")}</span><span><b>${esc(r.it ? it.title : r.title)}</b><small>${r.it ? [it.seconds ? clock(it.seconds) : "", fileSize(it.bytes)].filter(Boolean).join(" · ") : `${r.eps.length} 集`}</small></span></button>`;
      }).join("");
    if (html === last) return;
    last = html;
    list.innerHTML = html || `<p class="ph-none">还没有视频。跟助手说想看什么，它去下</p>`;
  };
  list.addEventListener("click", (e) => {
    const r = rows[e.target.closest("[data-i]")?.dataset.i];
    if (r) openPlayer(r.it || latest(r.eps));
  });
  document.body.append(page);
  draw();
  await load();
  draw();
  if (page.isConnected) tick = setInterval(async () => { if (document.hidden) return; await load(); draw(); }, 3000);
}
const latest = (eps) => {  // 一部剧点开放哪集：上次看的那集，没看过就第一集
  const all = watched();
  return [...eps].sort((a, b) => (watchOf(b, all)?.at || 0) - (watchOf(a, all)?.at || 0))[0] || eps[0];
};

// ---------- 播放 ----------
export async function playHere({ id, folder, edit, title, at }) {
  if (edit) return openPlayer({ id: edit, title: title || "剪好的视频", edit: true });
  if (!id && !folder) return openVideos();
  if (!LIST.items.length) await load();
  const find = () => LIST.items.find((x) => x.id === id || (folder && folderOf(x) === folder));
  const it = find() || (await load(), find());
  if (it) openPlayer(it, at); else toast("这个视频不在了，可能已经删掉", true);
}
const fileOf = (it) => `/api/${it.edit ? "edits" : "videos"}/file/${enc(it.id)}`;
const nameOf = (it) => it.id.split("/").pop() + (it.edit ? ".mp4" : "");
const fileFor = (it) => ({ url: fileOf(it), name: nameOf(it), bytes: it.bytes });
const RATES = [.5, .75, 1, 1.25, 1.5, 2];  // 控制条的按钮、图标、记住的倍速和静音都和电脑上的播放器（videos.js）一样
const pref = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
const keep = (k, v) => { try { localStorage.setItem(k, v); } catch { /* 存不下：下次用默认的 */ } };
const epOf = (it) => it.ep || 0;  // 电脑算好的第几集
const PART = 50;  // 集数多的剧分段列，一段这么多集
let current = null;
function openPlayer(it, at = null) {
  current?.();
  const eps = it.series ? LIST.items.filter((x) => x.series === it.series) : [];
  const have = new Map(eps.map((x) => [epOf(x), x]).filter(([n]) => n));
  const top = Math.max(0, ...have.keys());
  const nextOf = () => have.get([...have.keys()].filter((n) => epOf(it) && n > epOf(it)).sort((a, b) => a - b)[0]);
  const page = el(`<section class="ph-page ph-play"><header><button type="button" data-ui="close" data-x aria-label="返回">${icon("back")}</button><b></b><button type="button" class="ph-dots" data-ui="toggle" aria-label="更多" aria-haspopup="menu">${icon("more")}</button></header>
    <div class="menu ph-acts" role="menu" hidden><button type="button" role="menuitem" data-ui="view" data-save></button><button type="button" role="menuitem" data-ui="view" data-there>${icon("screen")}<span>在电脑上放</span></button>${
    it.edit ? "" : `<button type="button" role="menuitem" class="danger" data-command="video.delete">${icon("trash")}<span>删除</span></button>`}</div>
    <div class="ph-stage"><video playsinline preload="metadata"></video><span class="ph-wait" hidden></span><span class="vid-flash" hidden></span><span class="vid-flash ph-hud" hidden></span><span class="vid-resume" hidden></span><div class="vid-bar ph-bar">
      <button type="button" class="icon-btn" data-ui="view" data-act="play" aria-label="播放或暂停">${icon("pause-solid")}</button>
      <button type="button" class="icon-btn" data-ui="view" data-act="next" aria-label="下一集">${icon("next-solid")}</button>
      <label><input type="range" min="0" max="1000" value="0" aria-label="进度"></label>
      <span class="vid-time">0:00</span>
      <span class="vid-rate-wrap"><button type="button" class="vid-rate" data-ui="view" data-act="rate" aria-label="倍速" aria-haspopup="menu">1×</button>
        <div class="menu vid-menu vid-rates" role="menu" hidden>${RATES.map((r) => `<button type="button" role="menuitemradio" data-ui="view" data-rate="${r}">${r}×</button>`).join("")}</div></span>
      <button type="button" class="icon-btn" data-ui="view" data-act="mute" aria-label="静音">${icon("volume-solid")}</button>
      <button type="button" class="icon-btn" data-ui="view" data-act="full" aria-label="全屏">${icon("fullscreen")}</button></div></div>
    <div class="ph-scroll"><div class="ph-title"><b></b><small></small></div>${top > 1 ? `<h4>选集<small>已下载 ${have.size} 集</small></h4>${top > PART ? `<nav class="ph-parts"><button type="button" data-ui="view" data-part="have">已下载</button>${
    Array.from({ length: Math.ceil(top / PART) }, (_, i) => `<button type="button" data-ui="view" data-part="${i}">${i * PART + 1}-${Math.min(top, (i + 1) * PART)}</button>`).join("")}</nav>` : ""}<div class="ph-eps"></div>` : ""}</div></section>`);
  const $p = (s) => page.querySelector(s);
  const v = $p("video"), stage = $p(".ph-stage"), bar = $p(".ph-bar"), range = $p("input"), wait = $p(".ph-wait"), rates = $p(".vid-rates"), resume = $p(".vid-resume"), flash = $p(".vid-flash"), tip = $p(".ph-hud");
  let drag = false, aim = null, savedAt = 0, hide = 0, resumeTimer = 0, key = "";
  const btn = (a) => bar.querySelector(`[data-act=${a}]`);
  const show = () => {  // 放着的时候控制条过一会儿自己收起；倍速菜单开着、正在拖进度时不收
    stage.classList.add("show");
    clearTimeout(hide);
    if (!v.paused) hide = setTimeout(() => { if (v.paused) return; if (drag || aim != null || !rates.hidden) show(); else stage.classList.remove("show"); }, 3000);
  };
  const say = (text) => {
    flash.textContent = text;
    flash.hidden = false;
    flash.classList.remove("go"); void flash.offsetWidth; flash.classList.add("go");
  };
  flash.addEventListener("animationend", () => { flash.hidden = true; });
  const save = () => { if (v.duration) remember(key, v.currentTime, v.duration, it.watch); savedAt = v.currentTime; };
  const tracker = WatchTracker.track(v, () => ({ kind: it.edit ? "cut" : "dl", id: it.id }), "phone");  // 要在「放完接下一集」之前挂上
  const paint = () => {
    const t = aim ?? (drag ? range.value / 1000 * (v.duration || 0) : v.currentTime);
    if (!drag) range.value = v.duration ? t / v.duration * 1000 : 0;
    range.style.setProperty("--p", `${range.value / 10}%`);
    $p(".vid-time").textContent = `${clock(t)} / ${clock(v.duration || it.seconds)}`;
  };
  const drawPlay = () => { btn("play").innerHTML = icon(v.paused ? "play-solid" : "pause-solid"); show(); };
  const setRate = (r) => {
    v.playbackRate = v.defaultPlaybackRate = r;
    btn("rate").textContent = `${r}×`;
    page.querySelectorAll("[data-rate]").forEach((b) => {
      const on = Number(b.dataset.rate) === r;
      b.classList.toggle("on", on);
      b.setAttribute("aria-checked", on);
    });
    keep("cw.videoRate", String(r));
  };
  const drawMute = () => { btn("mute").innerHTML = icon(v.muted ? "volume-off-solid" : "volume-solid"); btn("mute").classList.toggle("off", v.muted); if (!quietNow()) keep("cw.videoMuted", v.muted ? "1" : "0"); };
  v.addEventListener("volumechange", drawMute);
  let part = null;  // 正列着哪一段："have" = 已下载的，数字 = 第几段
  const listPart = (p) => {
    const list = $p(".ph-eps"), tabs = $p(".ph-parts");
    if (!list || p === part) return;
    part = p;
    const all = p === "have" ? [...have.keys()].sort((a, b) => a - b)
      : Array.from({ length: Math.min(PART, top - p * PART) }, (_, i) => p * PART + i + 1);
    list.innerHTML = all.map((n) => `<button type="button" data-ui="view" data-ep="${n}">${n}</button>`).join("");
    tabs?.querySelectorAll("[data-part]").forEach((b) => {
      const on = b.dataset.part === String(p);
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on);
      if (on) tabs.scrollTo({ left: b.offsetLeft - (tabs.clientWidth - b.offsetWidth) / 2 });  // 选中的挪到中间
    });
  };
  const drawEps = () => page.querySelectorAll("[data-ep]").forEach((b) => {
    const e = have.get(+b.dataset.ep), saved = !!e && isKept(fileFor(e));
    b.className = `${e ? (e.id === it.id ? "on" : "") : "no"}${saved ? " kept" : ""}`.trim();
    b.setAttribute("aria-label", `第 ${b.dataset.ep} 集${saved ? "，已存到手机" : ""}`);
  });
  // 放这一个：换集也走这里，播放页不关，全屏着也不退出来
  const playOne = (next, from = null) => {
    if (key) { save(); tracker.cut(); }
    it = next;
    at = from;
    savedAt = 0;
    key = `${it.edit ? "c" : "v"}:${it.id}`;
    $p("header b").textContent = it.series ? it.series_title || it.series : "";
    $p(".ph-title b").textContent = it.title;
    $p(".ph-title small").textContent = [epOf(it) && top > 1 ? `第 ${epOf(it)} 集` : "", it.seconds ? clock(it.seconds) : ""].filter(Boolean).join(" · ");
    resume.hidden = true;
    btn("next").hidden = !nextOf();
    if (part !== "have") listPart(epOf(it) ? Math.floor((epOf(it) - 1) / PART) : 0);  // 跟着正在放的这一集
    drawEps();
    drawSave();
    if (it.width && it.height) stage.style.setProperty("--ar", `${it.width} / ${it.height}`);  // 先按这一集的比例摆好，不等加载完再变
    v.src = fileOf(it);
    paint();
    v.play().catch(() => drawPlay());
  };
  const goNext = () => { const n = nextOf(); if (n) { playOne(n); say(`第 ${epOf(n)} 集`); } };
  v.addEventListener("loadedmetadata", () => {
    stage.style.setProperty("--ar", `${v.videoWidth || 16} / ${v.videoHeight || 9}`);
    const w = watchOf(it);
    if (at != null) v.currentTime = at;
    else if (w && !w.done && w.t < v.duration * DONE_AT) {
      v.currentTime = w.t;
      resume.innerHTML = `已从 ${clock(w.t)} 继续<button type="button" data-ui="view" data-act="restart">从头看</button>`;
      resume.hidden = false;
      clearTimeout(resumeTimer);
      resumeTimer = setTimeout(() => { resume.hidden = true; }, 5000);
    }
    paint();
  });
  v.addEventListener("timeupdate", () => { paint(); if (Math.abs(v.currentTime - savedAt) > 5) save(); });
  v.addEventListener("pause", () => { save(); drawPlay(); });
  v.addEventListener("play", drawPlay);
  v.addEventListener("volumechange", drawMute);
  v.addEventListener("waiting", () => { wait.hidden = false; });
  for (const ev of ["playing", "seeked", "canplay", "error"]) v.addEventListener(ev, () => { wait.hidden = true; });
  v.addEventListener("error", () => { if (v.getAttribute("src")) toast("这个视频在手机上放不了，或者电脑断开了", true); });
  v.addEventListener("ended", goNext);
  range.addEventListener("input", () => { drag = true; paint(); show(); });
  range.addEventListener("change", () => { v.currentTime = range.value / 1000 * (v.duration || 0); drag = false; show(); });
  // 进出全屏时壳子转的是画面的截图：控制条先藏起来，不然会被截进去一起放大，换成真画面时图标突然变小。转稳了再淡入
  let bareTimer = 0;
  const bare = (on, wait = 0) => {
    clearTimeout(bareTimer);
    if (on) stage.classList.add("turning");
    bareTimer = setTimeout(() => stage.classList.remove("turning"), on ? 1500 : wait);  // 没等到转好的消息也放出来
  };
  const painted = () => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(ok, 30))));
  const toggleFull = async () => {
    if (stage.classList.contains("turning")) return;
    bare(true);
    await painted();
    if (!page.isConnected) return;
    if (document.fullscreenElement) { if (shell?.leaveFull) shell.leaveFull(); else document.exitFullscreen(); return; }  // 壳子先把画面转回原处再退
    const r = stage.getBoundingClientRect(), w = innerWidth;  // 壳子让画面从这里绕中心转过去
    shell?.place?.(r.left / w, r.top / w, r.width / w, r.height / w, (v.videoWidth / v.videoHeight) || 16 / 9);
    if (stage.requestFullscreen) stage.requestFullscreen().catch(() => bare(false)); else v.webkitEnterFullscreen?.();
  };
  stage.addEventListener("fullscreenchange", () => { btn("full").innerHTML = icon(document.fullscreenElement ? "minimize" : "fullscreen"); show(); });
  const drawn = () => requestAnimationFrame(() => requestAnimationFrame(() => {  // 按新大小画好了：壳子才换上真画面
    const full = !!document.fullscreenElement, wide = innerWidth > innerHeight;
    shell?.drawn?.(full, wide);
    if (!stage.classList.contains("turning") || (full && shell && !wide && v.videoWidth >= v.videoHeight)) return;  // 壳子还在转，没到横着的大小
    bare(false, shell ? (full ? 130 : 450) : 0);  // 进：等截图淡掉；出：等它转回原处
  }));
  addEventListener("resize", drawn);
  stage.addEventListener("fullscreenchange", drawn);
  shell?.tilt?.(true);
  const hud = (h) => {  // 滑动时画面中间的提示：进度、音量、亮度、倍速
    tip.hidden = !h;
    if (h) tip.innerHTML = h.icon ? `${icon(h.icon)}<i style="--p:${Math.round(h.level * 100)}%"></i>` : esc(h.text);
  };
  const gestures = playerGestures(stage, v, {
    seeking: (t, by) => {
      aim = t;
      if (t != null) { hud({ text: `${clock(t)} / ${clock(v.duration)}　${by < 0 ? "-" : "+"}${clock(Math.abs(by))}` }); show(); }
      paint();
    },
    seek: (t) => { v.currentTime = t; paint(); show(); },
    single: () => { if (stage.classList.contains("show") && !v.paused) stage.classList.remove("show"); else show(); },
    double: () => { if (v.paused) v.play(); else v.pause(); },
    hud,
  });
  stage.addEventListener("click", (e) => {
    const a = e.target.closest("[data-act]")?.dataset.act, pick = e.target.closest("[data-rate]");
    const open = !rates.hidden;
    rates.hidden = a === "rate" ? open : true;
    if (pick) setRate(Number(pick.dataset.rate));
    else if (a === "play") { if (v.paused) v.play(); else v.pause(); }
    else if (a === "next") goNext();
    else if (a === "mute") { v.muted = !v.muted; say(v.muted ? "静音" : "有声音了"); }
    else if (a === "full") toggleFull();
    else if (a === "restart") { v.currentTime = 0; resume.hidden = true; }
    else if (!e.target.closest(".ph-bar")) { if (!open) gestures.tapped(); return; }
    show();
  });
  window.cwLeave = () => {  // 返回键退全屏也走这里：先藏控制条再转
    if (!document.fullscreenElement) return false;
    toggleFull();
    return true;
  };
  const close = () => {
    save();
    tracker.stop();
    window.cwLeave = null;
    clearTimeout(bareTimer);
    clearTimeout(hide);
    clearTimeout(resumeTimer);
    gestures.stop();
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    shell?.tilt?.(false);
    removeEventListener("resize", drawn);
    v.removeAttribute("src");  // 马上断开，不在后面接着下
    v.load();
    page.remove();
    current = null;
  };
  const drop = pushLayer(close);
  current = () => { drop(); close(); };
  $p("[data-x]").addEventListener("click", () => current?.());
  const menu = page.querySelector(":scope > .menu"), dots = $p(".ph-dots"), saving = $p("[data-save]"), there = $p("[data-there]");
  const drawItem = saveButton(saving, () => fileFor(it), () => { menu.hidden = true; });
  const drawSave = () => {
    drawItem();
    const pct = savingPct(fileFor(it));  // 菜单收起来也看得到存了多少：⋯ 外面一圈
    dots.classList.toggle("going", pct != null);
    dots.style.setProperty("--p", `${pct || 0}%`);
  };
  followSaves(dots, () => [], drawSave);
  if (have.size && shell) {  // 选集上标出存过的
    followSaves(page, () => [...have.values()].map(fileFor), drawEps);
  }
  page.addEventListener("click", (e) => {
    const to = e.target.closest("[data-part]")?.dataset.part;
    if (to) { listPart(to === "have" ? to : +to); return drawEps(); }
    const n = +e.target.closest("[data-ep]")?.dataset.ep;
    if (!n || n === epOf(it)) return;
    if (have.get(n)) return playOne(have.get(n));
    current();
    document.querySelectorAll(".ph-page").forEach((p) => p.querySelector("[data-x]")?.click());  // 回到聊天，看它去下
    start(`下载《${it.series_title || it.series}》第 ${n} 集`);
  });
  // 在电脑上放：电脑的视频页从这一秒接着放，手机上停下
  there.addEventListener("click", async () => {
    const idle = there.innerHTML;
    there.disabled = true;
    there.textContent = "正在让电脑打开…";
    try {
      await Commands.server("video.play", { id: it.id, kind: it.edit ? "cut" : "dl", at: Math.floor(v.currentTime) });
      v.pause();
      toast("电脑上开始放了");
    } catch (e) { toast(e.message, true); }
    there.innerHTML = idle;
    there.disabled = false;
    menu.hidden = true;
  });
  // ⋯：存到手机、在电脑上放、删除；分析、剪辑、改名跟助手说一句就行
  dots.addEventListener("click", () => {
    const del = menu.querySelector("[data-command]");
    if (del) del.dataset.args = JSON.stringify({ id: it.id });  // 播放页里会换集
    menu.hidden = !menu.hidden;
  });
  page.addEventListener("click", (e) => {  // 点哪儿都收起；正在存、正在让电脑打开时留着，看得到进度
    const on = e.composedPath();
    if (on.includes(dots) || on.includes(there) || (on.includes(saving) && saving.classList.contains("going"))) return;
    menu.hidden = true;
  });
  menu.addEventListener("cw:command", async (e) => {  // 删好了：回到上一页，提示里能撤销
    const name = it.title;
    current?.();
    undoToast(e.detail, `「${name}」删掉了`);
    await load();
  });
  document.body.append(page);
  const r = Number(pref("cw.videoRate"));
  setRate(RATES.includes(r) ? r : 1);
  v.muted = pref("cw.videoMuted") === "1";
  quietVideo(v, () => pref("cw.videoMuted") === "1");
  drawMute();
  show();
  playOne(it, at);
}
