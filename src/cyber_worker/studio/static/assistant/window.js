// 助手窗：开合、开播、全屏
import { late } from "./late.js";
import {
  GAP,
  S,
  SCENE,
  active,
  assist,
  assistHead,
  body,
  canvas,
  chip,
  doing,
  el,
  esc,
  fab,
  fabFace,
  face,
  fsBar,
  fsCap,
  fsInput,
  fsSend,
  gameSay,
  input,
  live,
  me,
  placeLive,
  renderStrip,
  stopBody,
  syncSend,
} from "./shell.js";

// 前面的部分在调用时才用到的名字：一开始就挂到 late 上（函数声明会提升，和拆之前一样；读到的是活的值）
Object.defineProperties(late, {
  sync: { get: () => sync, enumerable: true },
});

// ---------- 开合 ----------
const closeBtn = assist.querySelector("[data-close]");
// 窗口顶上是角色：形象、名字、境界、在不在干活，卡面跟着境界升级
function renderHead(m, running) {
  assistHead.className = m ? `assist-head is-me me-l${m.level}` : "assist-head";
  assist.classList.toggle("has-me", !!m);
  const html = m
    ? `<span class="assist-me">${face(m)}</span><div class="assist-who"><span class="assist-name"><b>${esc(m.name)}</b><span class="assist-realm">${esc(m.realm)}</span></span>${typingNow() ? `<small class="typing">${QUIPS.assistant.statusTyping || "正在输入…"}</small>` : `<small class="${running ? "busy" : ""}"><i></i>${running ? QUIPS.assistant.statusBusy : QUIPS.assistant.statusIdle}</small>`}</div>`
    : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
  if (html !== S.headHtml || !assistHead.contains(closeBtn)) {  // 没变就不重画：重画会打断头像正在做的小动作
    S.headHtml = html;
    assistHead.innerHTML = html;
    assistHead.append(closeBtn);
  }
  if (m && !S.hinted) {
    S.hinted = true;
    const own = `让${m.name}干点什么…`;
    if (S.suggest) input.dataset.placeholder = own; else input.placeholder = own;
    input.setAttribute("aria-label", own);
    const line = body.querySelector("[data-empty-line]");
    if (line) line.textContent = QUIPS.assistant.idle;
  }
}
// 头部状态行：「正在输入…」只在真往外打字（typeChars）和连着发的几条气泡之间（typeGap，像真人：偶尔停一下再出现，typeRest）；
// 只要在处理你的话（思考中、规划中、操作中）就是「上班中」，具体在做什么聊天里那一行写着；什么都没在做才是「摸鱼中」
const typingNow = () => !!me() && ((S.typeChars || 0) > 0 || (!S.typeRest && (S.typeGap || 0) > 0));
export const refreshHead = () => renderHead(me(), !!S.run && active(S.run.data));
setInterval(() => {
  if (!S.open || S.typeRest || S.typeChars || !typingNow() || Math.random() > .12) return;
  S.typeRest = true;
  refreshHead();
  setTimeout(() => { S.typeRest = false; refreshHead(); }, 1000 + Math.random() * 1500);
}, 1200);
// 窗口开着、什么都没说：一分钟后吐槽一句
setInterval(() => {
  const line = body.querySelector("[data-empty-line]");
  if (S.open && line && me() && !input.value && Date.now() - S.openedAt > 60000) line.textContent = QUIPS.assistant.nudge;
}, 5000);
export const afterSync = [];  // sync 之后还要做的（场景页：报告现在的样子）
export function sync() {
  syncView();
  for (const f of afterSync) f();
}
function syncView() {
  if (SCENE) S.liveOpen = true;  // 没在干活时也留着直播画面（黑屏 + 输入栏），不收起
  assist.hidden = !S.open;
  fab.hidden = S.open;
  const running = !!S.run && active(S.run.data);
  live.hidden = !S.liveOpen;
  chip.hidden = S.liveOpen || !running || !S.run?.data?.live;
  const m = me();
  const busy = !!S.run && doing(S.run.data);  // 右下角亮点：真干活才亮
  renderHead(m, running);
  // 有角色：干活时圆圈、光环照旧，只把右下角的小点点亮（不写「在干活」）。没角色：还是「正在规划 · N 秒」
  fab.classList.toggle("is-me", !!m);
  fab.classList.toggle("is-busy", running);
  fab.className = fab.className.replace(/\bme-l\d\b/g, "").trim();
  if (m) fab.classList.add(`me-l${m.level}`);
  const busyText = running && !m ? `正在规划 · ${spanText(late.secOf(S.run))}` : "";
  const inner = m ? `${fabFace(m)}<i class="assist-dot${busy ? " on" : ""}"></i>`
    : running ? `<span class="assist-spin sm"></span><span data-busy></span>`
      : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
  if (inner !== S.fabInner) { S.fabInner = inner; fab.innerHTML = inner; }  // 重写会打断正在跳的头像
  const tick = fab.querySelector("[data-busy]");
  if (tick && tick.textContent !== busyText) tick.textContent = busyText;  // 每秒只换秒数，头像的小动作不被打断
  if (S.open || running) Greet.stop();
  fab.setAttribute("aria-label", running ? `打开${m ? m.name : "助手"}，看进度` : `打开${m ? m.name : "助手"}`);
  chip.style.right = S.open ? "" : `${innerWidth - fab.getBoundingClientRect().left + GAP}px`;  // 紧挨着按钮，按钮宽度会变
  live.classList.toggle("idle", !running);
  document.body.classList.toggle("live-full", S.full);
  document.body.classList.toggle("live-chat", S.full && S.chat);
  if (S.full) { live.hidden = false; assist.hidden = !S.chat; fab.hidden = true; chip.hidden = true; }
  fsBar.hidden = !S.full || S.chat;
  if (fsInput.placeholder !== input.placeholder) fsInput.placeholder = input.placeholder;
  const ava = face(m || { portrait: "🤖" });
  if (fsAva.innerHTML !== ava) fsAva.innerHTML = ava;
  syncSend();
  if (S.liveOpen) { placeLive(); late.wake(); }
  renderStrip();  // 进出全屏、推出聊天窗：帮手栏换地方
}
Greet.bind(fab, () => me()?.move ?? 0, (from) => late.enterChat(from));  // 按住放招，单击照常打开
export const working = () => !!S.run && active(S.run.data);
fab.addEventListener("click", () => late.enterChat(late.bubbleSpot(), Greet.poke(working())));
assist.querySelector("[data-close]").addEventListener("click", ((...a) => late.leaveChat(...a)));
function showLive(on) { S.liveOpen = on; S.liveClosedByUser = !on; late.saveView(); sync(); }
// 三格切换：并排小窗 / 居中中窗 / 全屏，现在是哪种就亮哪格
function setSize(size) {
  if (S.full) setFull(false);
  const small = size === "side";
  if (small !== !!S.small) {
    S.small = small;
    S.moved = null;  // 换大小后回到这个大小的默认位置
    live.querySelectorAll("[data-size]").forEach((x) => x.classList.toggle("on", x.dataset.size === size));
    late.saveView();
  }
  S.liveOpen = true; S.liveClosedByUser = false;
  if (!S.open) { S.open = true; S.openedAt = Date.now(); late.keepOpen(true); }  // 和全屏一样：切过去就能接着说话
  sync();
  input.focus();
}
// 命令 live.view：按钮（data-command）和助手说的「全屏」「放旁边」「收起」都走这里
Commands.on("live.view", ({ size }) => {
  if (size === "side" || size === "center") setSize(size);
  else if (size === "full") goFull();
  else if (size === "exit_full") setFull(false);
  else showLive(size === "show");
  return "";
});
addEventListener("resize", () => { if (S.liveOpen) placeLive(); });

// ---------- 开播：直播窗标题栏的按钮。没填过 stream key 时点它弹出设置面板，填过就直接开播；
// 直播中按钮变红显示时长，再点一下停播。状态在直播中每 2 秒轮询一次（时长每秒本地走） ----------
export const goBtn = live.querySelector("[data-go]");
const Go = { cfg: null, pop: null, ddOpen: false, poll: 0, tick: 0, busy: false, draft: {} };
const goState = () => Go.cfg?.status?.state || "off";
const goOn = () => ["connecting", "live", "reconnecting", "switching"].includes(goState());
function renderGo() {
  if (!Go.cfg) return;
  goBtn.hidden = false;
  const st = Go.cfg.status || {}, state = goState();
  const t = st.started ? clockText(Date.now() / 1000 - st.started) : "";
  const text = { connecting: "连接中…", live: `直播中 <small>${t}</small>`, reconnecting: `重连中 <small>${t}</small>`,
    switching: `换清晰度 <small>${t}</small>` }[state] || "开播";
  goBtn.classList.toggle("on", goOn());
  goBtn.dataset.command = goOn() ? "stream.stop" : "stream.start";
  goBtn.querySelector("span").innerHTML = text;
  goBtn.title = goOn() ? "点一下停播" : "开播";
  goBtn.setAttribute("aria-label", goOn() ? "停播" : "开播");
}
async function loadGo() {
  try { Go.cfg = await api("GET", "/api/stream"); } catch { return; }
  renderGo();
  syncGoPoll();
}
if (!SCENE) connectEvents((ev) => { if (ev.type === "stream_go") loadGo(); });  // 助手开播 / 停播了：按钮跟上
function syncGoPoll() {
  const want = goOn();
  if (want && !Go.poll) {
    Go.poll = setInterval(async () => {
      const was = goState();
      try { Go.cfg = await api("GET", "/api/stream"); } catch { return; }
      const st = Go.cfg.status || {};
      if (st.state === "failed" && was !== "failed") toast(st.error || "开播失败", true);
      renderGo();
      syncGoPoll();
    }, 2000);
    Go.tick = setInterval(renderGo, 1000);
  } else if (!want && Go.poll) {
    clearInterval(Go.poll); clearInterval(Go.tick);
    Go.poll = Go.tick = 0;
  }
}
function closeGoPop() { Go.pop?.remove(); Go.pop = null; Go.ddOpen = false; }
function goPopHtml() {
  const c = Go.cfg, d = Go.draft;
  const pid = d.platform || c.platform;
  const p = c.platforms.find((x) => x.id === pid) || c.platforms[0];
  const q = d.quality || c.quality;
  const items = platMenu(c.platforms, pid, "data-go-plat");
  const url = d.url ?? (pid === c.platform ? c.url : p.url);  // 换了平台：显示新平台的默认地址
  const get = p.key_link ? `<a class="go-get" href="${escapeHtml(p.key_link)}" target="_blank" rel="noopener">${escapeHtml(p.key_label)}</a>` : "";
  return `<b class="go-title">开播</b>
    <p class="muted">第一次开播填好就行，以后点一下直接开</p>
    <label class="go-label">直播平台</label>
    <div class="dd"><button type="button" class="dd-trigger" data-ui="toggle" data-go-dd aria-haspopup="listbox" aria-expanded="${Go.ddOpen}">${platLogo(p)}<span>${escapeHtml(p.name)}</span>${icon("chevron")}</button>
      <div class="menu dd-pop" role="listbox" ${Go.ddOpen ? "" : "hidden"}>${items}</div></div>
    <div class="go-lh"><label class="go-label" for="go-url">推流地址</label>${get}</div>
    <input class="input" id="go-url" data-go-field="url" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(`例如 ${p.example || p.url}`)}" value="${escapeHtml(url)}">
    <div class="go-lh"><label class="go-label" for="go-key">推流码</label>${get}</div>
    <input class="input" id="go-key" type="password" data-go-field="key" autocomplete="off" placeholder="${c.has_key ? `已填（末尾 ${escapeHtml(c.key_tail || "…")}）` : "粘贴推流码"}" value="${escapeHtml(d.key || "")}">
    <label class="go-label">清晰度</label>
    <div class="seg go-seg" role="radiogroup" aria-label="清晰度">${c.qualities.map((x) => `<button type="button" data-ui="pick" data-go-q="${x.id}" class="${x.id === q ? "on" : ""}">${escapeHtml(x.label)}</button>`).join("")}</div>
    <small class="go-note">${escapeHtml(c.qualities.map((x) => `${x.label} ${x.note}`).join(" · "))}</small>
    <button type="button" class="btn danger go-start" data-command="stream.start" data-go-start ${Go.busy ? "disabled" : ""}>${Go.busy ? "正在开播…" : "开播"}</button>`;
}
function renderGoPop() {
  if (!Go.pop) return;
  const focused = document.activeElement?.dataset?.goField;
  Go.pop.innerHTML = goPopHtml();
  hydrateIcons(Go.pop);
  if (focused) Go.pop.querySelector(`[data-go-field="${focused}"]`)?.focus();
}
// 浮在直播窗外（直播窗裁掉溢出的部分），贴着开播按钮的右下
function placeGoPop() {
  if (!Go.pop) return;
  const b = goBtn.getBoundingClientRect(), w = live.getBoundingClientRect();
  const top = b.bottom + 8;
  Object.assign(Go.pop.style, { top: `${top}px`, right: `${Math.max(8, innerWidth - w.right + 8)}px`, maxHeight: `${innerHeight - top - 12}px` });
}
function openGoPop() {
  Go.draft = {};
  Go.pop = el(`<div class="go-pop" role="dialog" aria-label="开播"></div>`);
  Go.pop.addEventListener("click", onGoPopClick);
  Go.pop.addEventListener("input", (e) => { const f = e.target.dataset?.goField; if (f) Go.draft[f] = e.target.value; });
  document.body.append(Go.pop);
  renderGoPop();
  placeGoPop();
  Go.pop.querySelector("[data-go-field]")?.focus();
}
addEventListener("resize", placeGoPop);
async function goStart(body) {
  Go.busy = true; renderGoPop();
  try {
    Go.cfg = await api("POST", "/api/stream/start", body);
    closeGoPop();
  } catch (err) {
    toast(err.message, true);
  } finally {
    Go.busy = false; renderGoPop();
  }
  renderGo();
  syncGoPoll();
}
// 开播 / 停播：直播窗上的按钮和弹窗里的「开播」走命令；助手说的「停播」在后台直接做（commands/live.py）
Commands.on("stream.stop", async () => {
  Go.cfg = await api("POST", "/api/stream/stop", {});
  renderGo(); syncGoPoll();
  return "";
});
Commands.on("stream.start", async (args, el) => {
  if (el?.matches("[data-go-start]")) {  // 弹窗里填好的
    const d = Go.draft;
    if (!d.key?.trim() && !Go.cfg.has_key) throw new Error("先填推流码：在直播平台的开播设置里复制");
    const p = Go.cfg.platforms.find((x) => x.id === d.platform);
    const url = d.url ?? (p && d.platform !== Go.cfg.platform ? p.url : null);
    if (!(url ?? Go.cfg.url)?.trim()) throw new Error("先填推流地址：在直播平台的开播设置里复制");
    await goStart({ platform: d.platform ?? null, quality: d.quality ?? null, url, key: d.key?.trim() || null });
    return "";
  }
  if (Go.pop) { closeGoPop(); return ""; }
  const c = Go.cfg;
  if (c && c.has_key && c.url) await goStart(null);  // 填过：直接开播
  else openGoPop();  // 第一次：先填推流地址和推流码
  return "";
});
function onGoPopClick(e) {
  if (e.target.closest("[data-go-dd]")) { Go.ddOpen = !Go.ddOpen; return renderGoPop(); }
  const plat = e.target.closest("[data-go-plat]");
  if (plat) { Go.draft.platform = plat.dataset.goPlat; Go.ddOpen = false; return renderGoPop(); }
  const q = e.target.closest("[data-go-q]");
  if (q) { Go.draft.quality = q.dataset.goQ; return renderGoPop(); }
  if (Go.ddOpen && clickedOutside(e, ".dd-pop")) { Go.ddOpen = false; renderGoPop(); }
}
addEventListener("pointerdown", (e) => {
  if (Go.pop && !e.composedPath().includes(Go.pop) && !e.composedPath().includes(goBtn)) closeGoPop();
});
addEventListener("keydown", (e) => { if (e.key === "Escape" && Go.pop) { closeGoPop(); goBtn.focus(); } });
if (!SCENE) loadGo();

// ---------- 全屏 ----------
export const fsAva = fsBar.querySelector(".fs-ava");
// macOS 的全屏是一个盖满屏幕的窗口（?cover=1）：系统全屏是单独的桌面空间，那时后台开的程序读不到窗口
export const COVER = new URLSearchParams(location.search).has("cover");
export const DRAFT_KEY = "cw.cover.draft";
async function goFull() {
  if (!COVER && /Mac/.test(navigator.platform)) {
    const storage = {};
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k.startsWith("cw.")) storage[k] = localStorage.getItem(k);
      }
    } catch { /* 读不到：全屏窗口里用默认 */ }
    storage[DRAFT_KEY] = input.value;  // 没打完的字带过去
    try {
      const r = await fetch("/api/assistant/cover", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ storage }) });
      if (r.ok && (await r.json()).ok) { input.value = ""; S.covered = true; late.watchCover(); return; }  // 全屏窗口盖在上面：这一页不打字、不出声
    } catch { /* 开不了：用浏览器的全屏 */ }
  }
  setFull(true);
}
export function setFull(on) {
  if (COVER && !on) { window.webkit?.messageHandlers?.cover?.postMessage("close"); return; }  // 关掉全屏窗口，回到浏览器
  if (on === S.full) return;
  S.full = on;
  S.chat = false;
  if (on) {
    cap.shown = false;  // 进全屏时字幕上已经有的那句不再从头打
    S.liveOpen = true;
    S.liveClosedByUser = false;
    late.saveView();
    fsInput.value = input.value;  // 没打完的字带过去
    input.value = "";
    if (!COVER && !SCENE) document.documentElement.requestFullscreen?.().catch(() => { /* 浏览器不让：照样铺满这一页 */ });
  } else {  // 退出全屏回到全屏之前的大小（并排还是居中），像看视频那样
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
    input.value = fsInput.value || input.value;
    fsInput.value = "";
    S.open = true;  // 退出后接着在聊天窗里说话
    S.openedAt = Date.now();
    late.keepOpen(true);
  }
  sync();
  renderCap();
  (on ? fsInput : input).focus();  // 全屏时在底下的输入框，退出后在聊天窗的输入框，打字不用先点
}
// 聊天窗从右边推出来，画面往左让；收回时画面再铺满
export function setChat(on) {
  if (!S.full || on === S.chat) return;
  S.chat = on;
  if (on) {
    S.open = true; S.openedAt = Date.now();
    // 聊天拉出来了：头像上冒着的「思考中」、回话和你那句的气泡都收起（接下来的回话在聊天窗里）
    Greet.unthink(); Greet.hush();
    document.querySelectorAll(".assist-mine").forEach((n) => n.remove());
  }
  sync();
  renderCap();
  if (on) { body.scrollTop = body.scrollHeight; input.focus(); } else fsInput.focus();
}
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && S.full) setFull(false); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && S.full) setFull(false); });
canvas.addEventListener("click", () => setChat(false));
// 双击画面切换大小，像看视频：全屏时退回原来的大小，不是全屏就进全屏
canvas.addEventListener("dblclick", (e) => {
  if (SCENE) return;
  e.preventDefault();
  if (S.full) setFull(false); else goFull();
});
fsBar.querySelector(".fs-chat").addEventListener("click", () => setChat(true));
fsBar.addEventListener("submit", (e) => {
  e.preventDefault();
  if (SCENE) return;
  const text = fsInput.value.trim();
  if (!text) {
    if (fsSend.dataset.kind === "stop") { fsSend.disabled = true; fetch("/api/assistant/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: stopBody() }).catch(() => {}); }
    return;
  }
  fsInput.value = "";
  syncSend();
  late.start(text);
});
// 字幕：做完的两步越往上越淡，正在做的这一步在小胶囊里，下面两行是它的想法，一个字一个字打出来，打满两行往上推一行
export const CAP_CPS = 40;  // 和聊天里打字一样快
const cap = { key: "", text: "", n: 0, timer: 0 };
const capTxt = fsCap.querySelector(".fs-txt"), capWin = fsCap.querySelector(".fs-win");
// 一行放得下：居中，整句的位置一开始就定好（没打到的字先透明占着位），字在原位出现、整行不左右挪。
// 放不下要换行、往上滚的：靠左，照常打
function paintCap() {
  capTxt.textContent = cap.text.slice(0, cap.n);
  if (cap.n < cap.text.length) capTxt.append(el(`<span class="fs-caret"></span>`));
  if (cap.one && cap.n < cap.text.length) capTxt.append(Object.assign(document.createElement("span"), { className: "fs-rest", textContent: cap.text.slice(cap.n) }));
  capTxt.style.transform = `translateY(${-Math.max(0, capTxt.scrollHeight - capWin.clientHeight)}px)`;
}
function fitsOneLine(text) {
  capTxt.textContent = text;
  const line = parseFloat(getComputedStyle(capTxt).lineHeight) || 24;
  const one = capTxt.scrollHeight < line * 1.5;
  capTxt.textContent = "";
  return one;
}
function typeCap() {
  cap.n = Math.min(cap.text.length, cap.n + 1);
  paintCap();
  if (cap.n >= cap.text.length) { clearInterval(cap.timer); cap.timer = 0; }
}
export function renderCap() {
  const d = S.run?.data;
  const show = S.full && !S.chat && !!d && (doing(d) || d.status === "waiting" || !active(d));
  fsCap.hidden = !show;
  if (!show) return;
  const steps = d.steps || [];
  const acting = d.status === "running" && d.phase === "act" && steps.length > 0;
  const before = acting ? steps.slice(0, -1) : steps;
  const doneLine = (st) => (st ? `${st.failed ? "✕" : "✓"} ${st.name}` : "");
  fsCap.querySelector(".d1").textContent = doneLine(before[before.length - 1]);
  fsCap.querySelector(".d2").textContent = doneLine(before[before.length - 2]);
  const ended = !active(d);
  const title = acting ? steps[steps.length - 1].doing || steps[steps.length - 1].name  // 在等模型：「思考中」
    : d.status === "waiting" ? "等你回答"
      : ended ? { done: "做完了", failed: "没做成", stopped: "已停下" }[d.status] || "做完了"
        : steps.length || !d.task ? "思考中" : "规划中";
  fsCap.querySelector(".fs-now span").textContent = title;
  fsCap.classList.toggle("ended", ended);
  // 只是回你一句话（没动手）：想完胶囊就收起来，只留回答的字幕；「做完了」只给干完的活
  fsCap.classList.toggle("talk", ended && d.status === "done" && !d.task && !steps.length);
  const end = ended ? ({ failed: "failed", stopped: "stopped" }[d.status] || "done") : "";
  const mark = fsCap.querySelector(".fs-end");  // 做完以后不再闪：只有这个小图标带颜色，字和胶囊不变
  if (mark.dataset.st !== end) { mark.dataset.st = end; mark.innerHTML = end ? icon({ done: "check", failed: "x", stopped: "stop" }[end]) : ""; }
  const raw = d.status === "waiting" || ended ? (d.status === "failed" ? [d.error?.replace(/[。.]$/, ""), d.hint].filter(Boolean).join("。") : d.note) || "" : gameSay(d, steps.length - 1, steps[steps.length - 1]) || "";
  const text = late.toYou(raw.replace(/^⟲ /, ""));
  if (text !== cap.text) {
    const goOn = text.startsWith(cap.text) && cap.text;  // 同一段想法变长了：接着打，不从头来
    cap.text = text;
    cap.one = fitsOneLine(text);
    capTxt.classList.toggle("one", cap.one);
    const seen = !cap.shown && text;  // 刚进全屏：已经有的这句之前看过，整句直接出来；之后的新想法才一个字一个字打
    cap.shown ||= !!text;
    if (!goOn) {
      cap.n = 0;
      capTxt.style.transition = "none";
      capTxt.style.transform = "none";
      void capTxt.offsetHeight;
      capTxt.style.transition = "";
    }
    if (late.calmMotion() || seen) cap.n = text.length;
    paintCap();
  }
  if (!cap.timer && cap.n < cap.text.length) cap.timer = setInterval(typeCap, 1000 / CAP_CPS);
}
