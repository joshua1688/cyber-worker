// 助手窗开合：点头像打开、收起飞回去，换页还开着，页面上的按钮和链接能叫它
import { secOf } from "./chain.js";
import { start, syncSend } from "./composer.js";
import { active, afterSync, doing, el, fabFace, face, me, PHONE, S, SCENE } from "./core.js";
import { ease } from "./cursor.js";
import { assist, chip, clearBtn, fab, fsBar, fsInput, input, live, liveItem } from "./dom.js";
import { fsAva, setChat } from "./fullscreen.js";
import { renderHead } from "./header.js";
import { GAP, placeLive } from "./layout.js";
import { wake } from "./live-view.js";
import { sticker } from "./stickers.js";
import { held } from "./takeover.js";
import { renderStrip } from "./workers.js";
export function sync() {
  syncView();
  for (const f of afterSync) f();
}
function syncView() {
  if (SCENE) S.liveOpen = true;  // 没在干活时也留着直播画面（黑屏 + 输入栏），不收起
  if (PHONE) { S.open = true; S.openedAt ||= Date.now(); S.liveOpen = S.full; }  // 手机上就是聊天：一直开着，直播画面只有铺满屏幕一种
  assist.hidden = !S.open;
  fab.hidden = S.open;
  const running = !!S.run && active(S.run.data);
  live.hidden = !S.liveOpen;
  for (const w of [assist, live]) if (w.hidden) w.classList.remove("still");  // 收起过了：再打开照旧放动画
  if (S.booting && !PHONE && !SCENE && S.liveOpen) live.classList.add("still");
  chip.hidden = S.liveOpen || !running || !S.run?.data?.live;
  const m = me();
  const busy = !!S.run && doing(S.run.data);  // 右下角亮点：真干活才亮
  renderHead(m, running);
  // 有角色：干活时圆圈、光环照旧，只把右下角的小点点亮（不写「在干活」）。没角色：还是「正在规划 · N 秒」
  fab.classList.toggle("is-me", !!m);
  fab.classList.toggle("is-busy", running);
  fab.className = fab.className.replace(/\bme-l\d\b/g, "").trim();
  if (m) fab.classList.add(`me-l${m.level}`);
  const busyText = running && !m ? `正在规划 · ${spanText(secOf(S.run))}` : "";
  const inner = m ? `${fabFace(m)}<i class="assist-dot${busy ? " on" : ""}"></i>`
    : running ? `<span class="assist-spin sm"></span><span data-busy></span>`
      : `<span class="assist-spark" aria-hidden="true">✦</span>助手`;
  if (inner !== S.fabInner) { S.fabInner = inner; fab.innerHTML = inner; }  // 重写会打断正在跳的头像
  const tick = fab.querySelector("[data-busy]");
  if (tick && tick.textContent !== busyText) tick.textContent = busyText;  // 每秒只换秒数，头像的小动作不被打断
  if (S.open || running) Greet.quiet(S.open);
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
  const held = running || S.queue.length > 0;  // 手上有活：清了会丢正在做的那件，等干完再清
  clearBtn.setAttribute("aria-disabled", String(held));  // 灰着但不 disabled：鼠标移上去要能出提示
  if (held) clearBtn.dataset.tip = "等助手干完手上的活再清"; else delete clearBtn.dataset.tip;
  const liveWord = S.liveOpen ? "收起直播窗" : "打开直播窗";
  if (liveItem.lastChild.textContent !== liveWord) {
    liveItem.lastChild.textContent = liveWord;
    liveItem.dataset.args = JSON.stringify({ size: S.liveOpen ? "hide" : "show" });
  }
  // 手动打开、手上没活也没留着的显示器：不放旧画面，写一句现在没在操作电脑
  const hasPic = !!S.image && (running || !!S.run?.data?.kept);
  live.querySelector(".lv-none").hidden = hasPic;
  syncSend();
  if (S.liveOpen) { placeLive(); wake(); }
  renderStrip();  // 进出全屏、推出聊天窗：帮手栏换地方
}
Greet.bind(fab, () => me()?.move ?? 0, (from) => enterChat(from));  // 按住放招，单击照常打开
export const working = () => !!S.run && active(S.run.data);
fab.addEventListener("click", () => enterChat(bubbleSpot(), Greet.poke(working())));
assist.querySelector("[data-close]").addEventListener("click", ((...a) => leaveChat(...a)));
// 换页时窗口开着就接着开着（同一个标签页里；不放动画，像没离开过）
const OPEN_KEY = "cw.assist.open", VIEW_KEY = "cw.live.view";
// 直播窗：并排还是居中、你有没有点「收起」。换页、刷新都照你上次选的（关掉这个标签页才忘）
export function saveView() {
  try { sessionStorage.setItem(VIEW_KEY, JSON.stringify({ small: !!S.small, closed: !!S.liveClosedByUser })); } catch { /* 隐私模式：换页回到默认 */ }
}
// 亮哪一格；引导里这两种大小由样式定（css/onboard.css .ob-live）
export function markSize() {
  live.classList.toggle("mid", !S.small);
  live.querySelectorAll("[data-size]").forEach((x) => x.classList.toggle("on", x.dataset.size === (S.small ? "side" : "center")));
}
export const keepOpen = (on) => { try { sessionStorage.setItem(OPEN_KEY, on ? "1" : ""); } catch { /* 隐私模式：换页就收起 */ } };

// 页面上的按钮叫助手（Assistant.open("提示语")），或者链接带 ?assistant=提示语：打开助手，提示语放进输入框
function openWith(hint) {
  S.open = true;
  S.openedAt = Date.now();
  keepOpen(true);
  sync();
  input.placeholder = hint || input.placeholder;
  input.focus();
}
// 页面上的入口替你跟助手说一句（视频页 ⋯「自动剪辑」）：打开助手窗，照你自己打字发出去一样
function sayFor(text) {
  openWith();
  start(text);
}
window.Assistant = { open: openWith, say: sayFor, sticker };
Commands.on("assistant.open", ({ hint } = {}) => { openWith(hint); return ""; });
const params = new URLSearchParams(location.search);
// 打开：气泡或头像展开成聊天窗，头像划一道弧线飞进标题栏。收起时倒着来。
const ZOOM_MS = 620;
// 没有气泡时（单击头像）也从气泡的位置和大小展开：从小圆圈放大是另一种感觉
const bubbleSpot = () => {
  const width = 190, height = 56, right = innerWidth - 84, bottom = innerHeight - 20;
  return { right, bottom, width, height, left: right - width, top: bottom - height };
};
export const calmMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let stopEntering = null;
const centre = (r) => [r.left + r.width / 2, r.top + r.height / 2];
const centred = (r) => [r.left + r.width / 2 - 27, r.top + r.height / 2 - 27];
const growFrom = (rect) => {
  const box = assist.getBoundingClientRect();
  assist.style.transformOrigin = "100% 100%";
  return [{ opacity: 0, transform: `translate(${rect.right - box.right}px, ${rect.bottom - box.bottom}px) scale(${rect.width / box.width}, ${rect.height / box.height})` }, { opacity: 1, transform: "none" }];
};
function flyFace(html, from, to, { lift, ms, ease, scale }, done) {
  const fly = el(`<div class="assist-fly">${html}</div>`);
  document.body.append(fly);
  const dx = to[0] - from[0], dy = to[1] - from[1];
  const frames = Array.from({ length: 21 }, (_, i) => {
    const u = i / 20, s = Math.sin(Math.PI * u);
    return { left: `${from[0] + dx * u}px`, top: `${from[1] + dy * u - lift * s}px`, transform: `rotate(${-20 * s}deg) scale(${scale[0] + (scale[1] - scale[0]) * u + .2 * s})` };
  });
  fly.animate(frames, { duration: ms, easing: ease }).onfinish = () => { done(); fly.remove(); };
}
// tier：干活时被来回点到第几档（Greet.poke），落座以后做小动作、冒气泡；0 = 不说话
export function enterChat(from, tier = 0) {
  const face = fab.querySelector(".assist-face");
  const start = face?.getBoundingClientRect();  // 放招放到一半点的：从它这会儿在的地方飞
  Greet.stop();  // 放招放到一半点的：招式先收掉，再按这个境界的动作飞进去
  const html = face?.innerHTML;
  S.open = true;
  S.openedAt = Date.now();
  keepOpen(true);
  sync();
  input.focus();
  const seatNow = () => assist.querySelector(".assist-me");
  if (calmMotion()) { Greet.tease(tier, seatNow(), null, () => {}); return; }
  assist.getAnimations().forEach((x) => x.cancel());  // 窗口自带的淡入会把它往下挪 8px：先关掉，不然量到的座位是偏的
  const seat = assist.querySelector(".assist-me");
  const spot = seat?.getBoundingClientRect();  // 窗口开始缩放之前量：量晚了头像会飞错地方
  assist.animate(growFrom(from), { duration: ZOOM_MS, easing: "cubic-bezier(.2, 1.1, .3, 1)" });
  if (!face || !seat) return;
  seat.style.visibility = "hidden";
  const size = seat.querySelector("img") ? 56 / 48 : 50 / 30;  // 落座时正好是座位上的大小
  stopEntering = Greet.enter(me()?.move ?? 0, html, centre(start), centre(spot), size, assist.querySelector(".assist-head"), () => {
    stopEntering = null;
    seat.style.visibility = "";
    if (S.open) Greet.tease(tier, seatNow(), seatNow(), () => {});  // 落座（招式自带落地回弹）放完才开始
  });
}
// 收起：窗口和头像同时开始、同时结束，用同一条曲线，头像落进圆圈的那一刻圆圈才出现
const OUT_MS = 420, OUT_EASE = "cubic-bezier(.45, 0, .75, .6)";
let closing = false;
function leaveChat() {
  if (S.full) { setChat(false); return; }
  const finish = () => { S.open = false; keepOpen(false); sync(); fab.focus(); };
  if (closing) return;
  const tier = Greet.poke(working());
  const faceNow = () => fab.querySelector(".assist-face");
  const tease = () => { if (!S.open) Greet.tease(tier, faceNow(), faceNow(), (spot) => enterChat(spot)); };
  stopEntering?.();  // 还没飞到就关：直接落座，再一起收回去
  if (calmMotion()) { finish(); tease(); return; }
  closing = true;
  fab.hidden = false;
  const home = fab.getBoundingClientRect();  // 按钮这时候藏着，先亮一下才量得到
  fab.hidden = true;
  const small = growFrom(home)[0].transform;  // 和头像一起收进圆圈
  const out = { duration: OUT_MS, fill: "forwards" };
  const shrink = assist.animate([{ transform: "none" }, { transform: small }], { ...out, easing: OUT_EASE });
  const fade = assist.animate({ opacity: [1, 1, 0], offset: [0, .6, 1] }, out);
  const seat = assist.querySelector(".assist-me");
  const end = () => {
    finish();
    closing = false;
    shrink.cancel();
    fade.cancel();
    if (seat) seat.style.visibility = "";
    const land = faceNow()?.animate([{ transform: "scale(1.15, .85)" }, { transform: "scale(.96, 1.05)" }, { transform: "none" }], { duration: 260 });
    if (land) land.onfinish = tease; else tease();  // 落回压扁放完才开始
  };
  if (seat && fab.classList.contains("is-me")) {  // 圆圈里有头像（干活时也是）：头像飞回圆圈
    const start = centred(seat.getBoundingClientRect());
    flyFace(seat.innerHTML, start, centred(home), { lift: 40, ms: OUT_MS, ease: OUT_EASE, scale: [seat.querySelector("img") ? 56 / 48 : 50 / 30, 1] }, end);
    seat.style.visibility = "hidden";
  } else shrink.onfinish = end;
}
Commands.on("assistant.window", ({ open }) => {
  if (open && !S.open) enterChat(bubbleSpot());
  else if (!open && S.open) leaveChat();
  return open ? "助手窗打开了" : "收起来了，点右下角的头像再打开";
});
// 换页、刷新后照上次的样子：直播窗并排还是居中、收没收，助手窗开没开
export function restoreWindow() {
  try {
    const v = JSON.parse(sessionStorage.getItem(VIEW_KEY) || "null");
    if (v) {
      S.small = !!v.small;
      S.liveClosedByUser = !!v.closed;
      markSize();
    }
  } catch { /* 读不到就用默认 */ }
  try { if (sessionStorage.getItem(OPEN_KEY)) { S.open = true; S.openedAt = Date.now(); if (!PHONE && !SCENE) assist.classList.add("still"); } } catch { /* 同上 */ }
}
// 链接带 ?assistant=提示语：打开助手，提示语放进输入框；带 ?draft=一句话：替你把开头写好，接着补上链接、名字再发
export function openFromLink() {
  if (params.has("draft")) {
    const said = params.get("draft");
    openWith();
    input.value = said;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.setSelectionRange(said.length, said.length);
    params.delete("draft");
    history.replaceState(null, "", location.pathname + (params.size ? `?${params}` : ""));
  }
  if (params.has("assistant")) {
    openWith(params.get("assistant"));
    params.delete("assistant");
    history.replaceState(null, "", location.pathname + (params.size ? `?${params}` : ""));
  }
}
