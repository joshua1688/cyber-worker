// 换页、刷新后助手窗像没动过：离开这一页时记下看到哪、展开了哪些步骤、没发出去的字，还有窗口当时的样子；
// 下一页先把那个样子摆出来（assistant.js，不挂任何事件），真的窗口在底下画好、停到原处再换上。只在同一个标签页里记
import { attachAgain, attachedNow } from "./attach.js";
import { syncSend } from "./composer.js";
import { active, COVER, el, PHONE, S, SCENE } from "./core.js";
import { assist, body, canvas, input, live } from "./dom.js";
import * as older from "./older.js";
import { quoteAgain, quotedNow } from "./reply.js";
import { atEnd, jump, settleScroll } from "./scroll.js";
import { isBusy, renderStrip, runOf } from "./workers.js";

const PAGE_KEY = "cw.assist.page", LOOK_KEY = "cw.assist.look";
const LOOK_MAX = 3e6;       // 样子最多存这么多字符（sessionStorage 一共约 5 MB）
const PICTURE_MS = 1200;    // 等看得见的图片、直播的第一帧，最多这么久
const HEAD_CHARS = 60;      // 认一条消息用开头这么多字
const NEARBY = 60;          // 从记下的那条起最多往后找几个
const OFF = SCENE || PHONE || COVER;

const read = () => {
  if (OFF) return {};
  try { return JSON.parse(sessionStorage.getItem(PAGE_KEY) || "null") || {}; } catch { return {}; }
};
const was = read();
const opened = new Set(was.open || []);   // 展开着步骤的几件事
export const wasOpen = (id) => opened.has(id);
export const noteOpen = (id, on) => { if (on) opened.add(id); else opened.delete(id); };
export const lineOf = (id) => was.lines?.[id];  // 正在做的那件的开场白
export function forgetPage() { opened.clear(); was.place = was.sub = null; }  // 清空、重画聊天：展开和位置都不算数了

// ---------- 离开时记 ----------
const words = (n) => n.textContent.replace(/\s+/g, " ").trim().slice(0, HEAD_CHARS);
const KEYED = "[data-entry], [data-run], [data-slot]";
const keyOf = (n) => (n.dataset.run ? ["run", n.dataset.run] : n.dataset.entry ? ["entry", n.dataset.entry] : ["slot", n.dataset.slot]);
const shownNodes = () => [...body.children].filter((n) => n.getClientRects().length);
// 看到哪：最上面看得见的那条是谁、离顶上多远。记的是消息，不是像素总高：上面、下面多了东西也对得上
function placeNow() {
  if (atEnd()) return { end: true };
  const edge = body.getBoundingClientRect().top;
  const all = shownNodes().filter((n) => !n.matches(".assist-time, .assist-older"));
  const i = all.findIndex((n) => n.getBoundingClientRect().bottom > edge + 1);
  if (i < 0) return { end: true };
  let k = i;
  while (k > 0 && !all[k].matches(KEYED)) k--;
  if (!all[k].matches(KEYED)) return { end: true };
  const key = keyOf(all[k]);
  while (k > 0 && all[k - 1].matches(KEYED) && String(keyOf(all[k - 1])) === String(key)) k--;  // 同一件事从它的第一条数起
  return { key, nth: i - k, text: words(all[i]), off: all[i].getBoundingClientRect().top - edge };
}
function findPlace({ key: [kind, id], nth, text }) {
  const first = body.querySelector(`:scope > [data-${kind}="${CSS.escape(id)}"]`);
  if (!first) return null;
  const all = shownNodes().filter((n) => !n.matches(".assist-time, .assist-older"));
  const k = all.indexOf(first), near = all.slice(k, k + NEARBY);
  const same = near.map((n, i) => [n, Math.abs(i - nth)]).filter(([n]) => words(n) === text).sort((a, b) => a[1] - b[1])[0];
  return same?.[0] || near[nth] || first;
}
// 图片换成现在看得见的这么大一张：下一页不用等它重新加载
function still(img, w, h, type) {
  const c = document.createElement("canvas"), k = Math.min(2, devicePixelRatio || 1);
  c.width = Math.round(w * k);
  c.height = Math.round(h * k);
  const iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
  const cover = img.tagName === "IMG" && getComputedStyle(img).objectFit === "cover";
  const s = (cover ? Math.max : Math.min)(c.width / iw, c.height / ih);
  c.getContext("2d").drawImage(img, (c.width - iw * s) / 2, (c.height - ih * s) / 2, iw * s, ih * s);
  return c.toDataURL(type, .85);
}
function lookOf(win) {
  const copy = win.cloneNode(true);
  const from = [...win.querySelectorAll("img")], to = [...copy.querySelectorAll("img")];
  const view = win.getBoundingClientRect();
  from.forEach((img, i) => {
    const r = img.getBoundingClientRect();
    if (!r.width || r.bottom < view.top || r.top > view.bottom || !img.complete || !img.naturalWidth) return;
    try { to[i].src = still(img, r.width, r.height, "image/webp"); to[i].removeAttribute("loading"); to[i].setAttribute("decoding", "sync"); } catch { /* 别的网站的图读不出来：照原地址 */ }
  });
  let top = null, gutter = 0;
  if (win === assist) {  // 聊天只留看得见的那几条，下一页照原来的高低摆
    const list = copy.querySelector(".assist-body"), box = body.getBoundingClientRect();
    const keep = [...body.children].map((n) => { const r = n.getClientRects().length && n.getBoundingClientRect(); return r && r.bottom > box.top && r.top < box.bottom ? r.top - box.top : null; });
    [...list.children].forEach((n, i) => { if (keep[i] == null) n.remove(); });
    top = keep.find((x) => x != null) ?? null;
    gutter = body.offsetWidth - body.clientWidth;
    copy.querySelector(".assist-form input").setAttribute("value", input.value);
  } else if (canvas.width) {
    const pic = el(`<img class="live-screen" alt="" decoding="sync">`);
    pic.src = canvas.toDataURL("image/jpeg", .85);
    copy.querySelector("canvas").replaceWith(pic);
  }
  copy.querySelectorAll("[id]").forEach((n) => n.removeAttribute("id"));
  copy.classList.remove("under");
  copy.classList.add("still", "assist-look");
  return { html: copy.outerHTML, top, gutter };
}
function leave() {
  try {
    const lines = Object.fromEntries(Object.values(S.runs).filter((r) => r.line).map((r) => [r.id, r.line]));
    const typing = document.activeElement === input;
    sessionStorage.setItem(PAGE_KEY, JSON.stringify({
      place: S.open && !S.full ? placeNow() : null, sub: S.sub, open: [...opened].slice(-200), lines, moved: S.moved,
      draft: { text: input.value, at: [input.selectionStart, input.selectionEnd], typing, quote: quotedNow(), files: attachedNow() },
    }));
  } catch { /* 隐私模式、存满了：换页回到默认 */ }
  try {
    sessionStorage.removeItem(LOOK_KEY);
    if (S.full || (!S.open && !S.liveOpen)) return;
    const look = { at: Date.now(), size: [innerWidth, innerHeight], wins: [live, assist].filter((w) => !w.hidden).map(lookOf) };
    const text = JSON.stringify(look);
    if (text.length < LOOK_MAX) sessionStorage.setItem(LOOK_KEY, text);
  } catch { /* 存不下：下一页直接画，不先摆样子 */ }
}
if (!OFF) addEventListener("pagehide", leave);

// ---------- 打开时照着来 ----------
const looks = () => document.querySelectorAll(".assist-look");
const lookFor = (win) => [...looks()].find((n) => n.classList.contains(win === live ? "live-win" : "assist-win"));
// 样子还摆着时真的窗口先藏在底下，不然阴影会叠两层
export function hideUnderLook() {
  if (OFF) return;
  for (const w of [assist, live]) w.classList.toggle("under", !!lookFor(w));
  if (was.place?.key) jump.style.animation = "none";  // 停在上面时「回到最新消息」本来就在：不再弹一次
  if (was.moved) S.moved = was.moved;
  const d = was.draft;
  if (!d) return;
  if (d.text) { input.value = d.text; syncSend(); }
  if (d.files?.length) attachAgain(d.files);
  if (d.quote) quoteAgain(d.quote);
}
function swap(win) {
  lookFor(win)?.remove();
  win.classList.remove("under");
}
const until = (ok) => new Promise((done) => {
  const t0 = performance.now();
  const tick = () => (ok() || performance.now() - t0 > PICTURE_MS ? done() : setTimeout(tick, 16));
  tick();
});
const picturesReady = () => {
  const box = body.getBoundingClientRect();
  return [...assist.querySelectorAll("img")].every((n) => { const r = n.getBoundingClientRect(); return n.complete || !r.width || r.bottom < box.top || r.top > box.bottom; });
};
const stateKnown = () => !active(S.run?.data) || S.stateSeen;  // 正在做的那件：第一次状态到了，它问的、你答的才画全
async function backToPlace() {
  if (was.sub) {  // 正看着其中一个帮手的过程：等它的卡片画好，接着看它的；换页那一下它做完了就回主聊天
    const working = () => S.workers.some((w) => runOf(w) === was.sub && isBusy(w));
    await until(() => stateKnown() && (S.runs[was.sub]?.card?.isConnected || !working()));
    if (S.runs[was.sub]?.card?.isConnected) { S.sub = was.sub; renderStrip(); }
  }
  const p = was.place;
  let n = null;
  if (p?.key && S.open) n = findPlace(p) || await older.reach(() => findPlace(p));
  const put = () => {
    if (n?.isConnected) body.scrollTop += n.getBoundingClientRect().top - body.getBoundingClientRect().top - p.off;
    else body.scrollTop = body.scrollHeight;
  };
  put();
  settleScroll();
  await until(() => picturesReady() && stateKnown());
  put();
  settleScroll();
}
// 聊天、正在做的事都画好以后：停到原处，换掉摆着的样子
export async function resume() {
  if (OFF) return;
  until(() => live.hidden || S.image).then(() => swap(live));
  try { await backToPlace(); } finally {
    swap(assist);
    const d = was.draft;
    if (S.open && d?.typing && document.activeElement === document.body) {
      input.focus({ preventScroll: true });
      if (d.text && input.value === d.text) input.setSelectionRange(...d.at);
    }
  }
}
