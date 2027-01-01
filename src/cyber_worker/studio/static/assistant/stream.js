// 开播：直播窗标题栏的「开播」，第一次填推流地址，直播中显示时长
import { el, SCENE } from "./core.js";
import { body, live } from "./dom.js";

// ---------- 开播：直播窗标题栏的按钮。没填过 stream key 时点它弹出设置面板，填过就直接开播；
// 直播中按钮变红显示时长，再点一下停播。状态在直播中每 2 秒轮询一次（时长每秒本地走） ----------
export const goBtn = live.querySelector("[data-go]");
const Go = { cfg: null, pop: null, ddOpen: false, poll: 0, tick: 0, busy: false, draft: {} };
const goState = () => Go.cfg?.status?.state || "off";
export const goOn = () => ["connecting", "live", "reconnecting", "switching"].includes(goState());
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
export async function loadGo() {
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
addEventListener("resize", throttle(placeGoPop));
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
