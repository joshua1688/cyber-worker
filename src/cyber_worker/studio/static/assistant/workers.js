// 几个帮手同时在干：标题下面的切换条，切过去看哪个帮手
import { note } from "./bubbles.js";
import { cardHtml } from "./chain.js";
import { active, el, esc, S, SCENE } from "./core.js";
import { placeCursor } from "./cursor.js";
import { assist, assistHead, body, fsBar } from "./dom.js";
import { resetFx } from "./effects.js";
import { MIN_LIVE_W, room } from "./layout.js";
import { drawLive } from "./live-view.js";
import { onState, tell } from "./run.js";
import { view } from "./scene.js";
import { heard } from "./talk.js";
import { sync } from "./window.js";
import { openSub, renderWork } from "./work-dock.js";

// ---------- 帮手栏：两个以上帮手同时干活时才出现（一个就是平常的聊天）。一格 = 图标 + 简称；
// 橙边 = 在等你回答，绿边 = 直播窗正放着它。放不下的收进「+N」。点一格：直播窗、字幕、思考链换成它的 ----------
export const strip = el(`<div class="wk-strip" hidden></div>`);
assistHead.after(strip);

const WK_SHOWN = 3;
export const stopBody = () => JSON.stringify({ worker: S.run?.data?.worker || "" });  // 停正看着的那个帮手
export const wkBusy = () => S.workers.filter((w) => w.status === "running" || w.status === "waiting");
const wkTip = (w) => `${w.title} · ${w.status === "waiting" ? "在等你回答" : w.progress || "在干活"}`;
export const isBusy = (w) => w.status === "running" || w.status === "waiting";
// 做完的：打勾；还没点进去看过的再带个小圆点
const wkChip = (w) => {
  const done = !isBusy(w), on = S.sub ? runOf(w) === S.sub : w.focus;
  return `<button class="wk-chip${w.status === "waiting" ? " ask" : ""}${on ? " on" : ""}${done ? " done" : ""}${done && !w.seen ? " new" : ""}" type="button" data-ui="nav" data-wk="${esc(w.id)}" title="${esc(done ? `${w.title}（做完了${w.seen ? "" : "，还没看"}）` : wkTip(w))}"><span>${done ? icon("check") : esc(w.icon || "✦")}</span>${esc(w.short || w.title)}</button>`;
};
// 帮手栏放谁：在主聊天里只放在干的，做完的回答就在你那句话下面，不用再占一格；
// 正看着某个帮手的过程时，刚做完的先留着（S.stay），回到主聊天一起收掉。每个页面各管各的，电脑上开着的页面不会把手机上正看的收走
const order = (w) => Number(w.id.slice(1)) || 0;
function wkShown() {
  const busy = wkBusy();
  if (!S.sub) return busy;
  const ids = new Set(busy.map((w) => w.id));
  return [...busy, ...[...S.stay.values()].filter((w) => !ids.has(w.id))].sort((x, y) => order(x) - order(y));
}
// 状态换成新的以前：正看着过程时做完的记下来
export function keepDone(next) {
  if (!S.sub) return;
  for (const w of wkBusy()) {
    const now = next.find((x) => x.id === w.id), id = runOf(w);
    if ((!now || !isBusy(now)) && id) S.stay.set(w.id, { ...w, ...now, status: now?.status || "done", focus: false, run: { id }, seen: id === S.sub });
  }
}
// 正看着的那个做完了、别的还在干：主聊天换成看还在干的（停止键、直播窗跟着它），等它的回答打完字再换
export function lookAtBusy() {
  if (SCENE || S.sub || !S.run || active(S.run.data) || (S.typeChars || 0) > 0 || (S.typeGap || 0) > 0) return;
  const busy = wkBusy(), w = busy.find((x) => x.status === "waiting") || busy[0];
  if (w) focusWorker(w.id);
}
// 帮手 → 它这件事（正看着的那个，帮手卡片里不带 run：记下来，点回它时不用等后台）
export const workerRun = {};
export const runOf = (w) => w && (w.run?.id || (w.focus ? S.run?.id : null) || workerRun[w.id] || null);
export function renderStrip() {
  const busy = wkBusy(), list = wkShown();
  const many = list.length >= 2;
  renderWork(list, many);
  strip.hidden = !many;
  // 全屏时画面上不放帮手栏（在推出的聊天面板里切换）；有帮手等你回答，聊天按钮亮小橙点
  fsBar.querySelector(".fs-chat")?.classList.toggle("ask", busy.some((w) => w.status === "waiting"));
  if (!many) { S.wkPop?.remove(); S.wkPop = null; return; }
  const shown = list.slice(0, WK_SHOWN);
  const at = list.findIndex((w) => (S.sub ? runOf(w) === S.sub : w.focus));
  if (at >= WK_SHOWN) shown[WK_SHOWN - 1] = list[at];  // 正看着的收在「+N」里：换到最后一格，看得到在看谁
  const more = list.length - shown.length;
  const html = shown.map((w) => wkChip(w)).join("") + (more ? `<button class="wk-more" type="button" data-ui="toggle" data-wk-more aria-label="还有 ${more} 个帮手">+${more}</button>` : "");
  if (html !== strip.dataset.html) { strip.dataset.html = html; strip.innerHTML = html; }
  if (S.wkPop) S.wkPop.innerHTML = list.map((w) => `<button class="wk-row${w.status === "waiting" ? " ask" : ""}${w.focus ? " on" : ""}" type="button" data-ui="nav" data-wk="${esc(w.id)}"><span>${esc(w.icon || "✦")}</span><b>${esc(w.title)}</b><small>${esc(!isBusy(w) ? "做完了" : w.status === "waiting" ? "等你回答" : w.progress || "在干活")}</small></button>`).join("");
}
strip.addEventListener("click", (e) => {
  const chipEl = e.target.closest("[data-wk]");
  if (chipEl) { chipClick(chipEl.dataset.wk); return; }
  if (!e.target.closest("[data-wk-more]")) return;
  if (S.wkPop) { S.wkPop.remove(); S.wkPop = null; return; }
  S.wkPop = el(`<div class="wk-pop" role="menu"></div>`);
  assist.append(S.wkPop);
  S.wkPop.style.top = `${strip.offsetTop + strip.offsetHeight + 4}px`;
  S.wkPop.addEventListener("click", (ev) => { const row = ev.target.closest("[data-wk]"); if (row) chipClick(row.dataset.wk); });
  renderStrip();
});
addEventListener("pointerdown", (e) => { if (S.wkPop && !e.composedPath().includes(S.wkPop) && !e.target.closest("[data-wk-more]")) { S.wkPop.remove(); S.wkPop = null; } });
addEventListener("keydown", (e) => { if (e.key === "Escape" && S.wkPop) { S.wkPop.remove(); S.wkPop = null; } });
// 点帮手栏一格：换成看它（进行区、直播窗跟着换）；在子对话里就换成它的子对话
function chipClick(id) {
  const runId = runOf(wkShown().find((x) => x.id === id));
  if (S.sub && runId) { openSub(runId); return; }
  focusWorker(id);
}
export function focusWorker(id) {
  S.wkPop?.remove(); S.wkPop = null;
  // 点下去马上切（等后台推新状态要一两秒，像没点上）；后台的状态随后再对齐
  const w = S.workers.find((x) => x.id === id), run = S.runs[runOf(w)];
  if (w && run && run !== S.run) {
    S.workers.forEach((x) => { x.focus = x.id === id; });
    switchTo(run);
    run.card.innerHTML = cardHtml(run);
    renderStrip();
    sync();
  }
  fetch("/api/assistant/focus", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ worker: id }) })
    .then(() => (S.ws ? null : fetch("/api/assistant/state").then((r) => r.json()).then(({ run: d }) => { if (d) onState(d); })))  // 都做完以后没有推送了：自己核对一次
    .catch(() => {});
}
// 换成看另一个帮手：卡片还是它自己的那张，光标、波纹、标签重新来（画面等它那块屏的下一帧）
export function switchTo(run) {
  const ops = run.data?.ops || [];
  run.opsSeen = ops.length ? ops[ops.length - 1].n : run.opsSeen ?? 0;  // 切过去：它之前做的不补放声音
  if (S.run !== run) {  // 换了看哪个帮手：旧画面不留（它没有画面时还停在上一个的最后一帧，像没切过去）
    S.image?.close?.();
    S.image = null;
  }
  S.run = run;
  resetFx();
  S.cursor = null;
  S.label = null;
  S.typed = null;
  if (run.data) placeCursor(run.data);
  if (run.data?.live && !run.data.quiet && !S.liveClosedByUser && room() >= MIN_LIVE_W) S.liveOpen = true;
  drawLive();  // 马上换：有画面的等它下一帧，没画面的写明在后台干活
}
// 拿不准的事先凭印象回的那句（「好像是…我查一下」）：放在你那句后面、卡片前面，只放一次
export function hunchOf(run, d) {
  if (!d.hunch || run.hunchShown) return;
  run.hunchShown = true;
  const card = run.card;
  if (!card.isConnected) return;  // 只为接着放画面的空卡片：这句早在聊天记录里了
  card.hidden = true;  // 先把这句说完，再出卡片（「规划中」）；后台照常同时在查
  const was = S.restoring;
  S.restoring ||= !!run.resumed;  // 换页、刷新前就说过了：直接摆上，不重新打一遍
  const said = note(d.hunch, "", { id: run.id, tail: card.previousElementSibling }, true);
  S.restoring = was;
  said.then(() => {
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    card.hidden = false;
    if (keep) body.scrollTop = body.scrollHeight;
  });
}
// 没在看的帮手：卡片照常更新（收着也更新，点开就是最新的），回话冒气泡，做完把结果写进聊天
export function onOther(d) {
  const run = S.runs[d.id];
  if (!run) return;
  const before = run.data;
  run.data = d;
  run.secAt = performance.now();
  heard(run, d);
  hunchOf(run, d);
  run.card.innerHTML = cardHtml(run);
  if (!active(d) && active(before) && !run.told) tell(run, d);
}
