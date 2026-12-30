// 几个帮手同时干活：主聊天按时间排，在干的事各收成一行（谁在做、做到哪）；正看着的那个帮手最新几步
// 固定在输入框上面（进行区；手机屏幕小，没有这块，进度就写在那一行上）。点一行或「看全过程」进它的子对话：只有它这件事，「‹ 全部」回主聊天
import { cardHtml, secOf } from "./chain.js";
import { wordsOf } from "./cards.js";
import { active, el, esc, PHONE, S } from "./core.js";
import { assist, body } from "./dom.js";
import { focusWorker, isBusy, lookAtBusy, renderStrip, runOf, strip } from "./workers.js";

const DOCK_STEPS = 3;  // 进行区放最新几步
export const dock = el(`<div class="wk-dock" hidden></div>`);
export const subHead = el(`<div class="wk-sub" hidden></div>`);

const workerOf = (list, id) => list.find((w) => runOf(w) === id);
const goal = (run) => run.data?.objective || run.data?.text || "";
// 一行的标题：帮手名 · 目标；说的是同一句就只写一遍。手机上窄，只写一个
const same = (a, b) => a.replace(/[\s\p{P}]/gu, "") === b.replace(/[\s\p{P}]/gu, "");
function rowTitle(w, run) {
  const name = (w?.title || "").replace(/。$/, ""), want = wordsOf(goal(run)).replace(/。$/, "");
  if (!name || !want || same(name, want)) return name || want || "帮手";
  return PHONE ? name : `${name} · ${want}`;
}
const doingText = (w, run) => (w?.status === "waiting" || run.data?.status === "waiting" ? "在等你回答" : w?.progress || run.data?.steps?.at(-1)?.name || "在干活");

// list：帮手栏上的帮手；many：两个以上（一个就是平常的聊天，什么都不收）
export function renderWork(list, many) {
  if (!dock.isConnected) { assist.querySelector(".assist-foot").before(dock); strip.after(subHead); }  // 和 workers.js 互相引用：用到时才放
  if (S.sub && !S.runs[S.sub]?.card?.isConnected) { S.sub = null; S.stay.clear(); }  // 聊天重画过、清空了：回主聊天
  const folded = new Set(many && !S.sub ? list.filter(isBusy).map(runOf).filter(Boolean) : []);
  for (const [id, run] of Object.entries(S.runs)) {
    const fold = folded.has(id) && !!run.card?.isConnected && !!run.data;
    run.card?.classList.toggle("wk-folded", fold);
    if (!fold) { run.rowEl?.remove(); continue; }
    const w = workerOf(list, id);
    run.rowEl ||= el(`<button class="wk-line" type="button" data-ui="nav" data-wk-open="${esc(id)}"></button>`);
    if (run.rowEl.previousElementSibling !== run.card) run.card.after(run.rowEl);
    run.rowEl.dataset.run = id;
    run.rowEl.classList.toggle("on", S.run === run);
    run.rowEl.classList.toggle("ask", w?.status === "waiting");
    const html = `<span class="wk-ic">${esc(w?.icon || "✦")}</span><span class="wk-tx"><b>${esc(rowTitle(w, run))}</b><small>${w?.status === "waiting" ? "" : `<span class="assist-spin sm"></span>`}<span class="wk-now">${esc(doingText(w, run))}</span><span class="wk-sec">· <span data-row-sec></span></span></small></span><span class="wk-go">›</span>`;
    if (run.rowEl.dataset.html !== html) {  // 秒数不算在里面：每秒重画的话，圈会一直从头转
      run.rowEl.dataset.html = html;
      run.rowEl.innerHTML = html;
      const spin = run.rowEl.querySelector(".assist-spin");
      if (spin) spin.style.animationDelay = `${-((performance.now() / 1000) % .8).toFixed(3)}s`;  // 换了一步重画时接着转
    }
    run.rowEl.querySelector("[data-row-sec]").textContent = spanText(secOf(run));
  }
  for (const n of body.children) n.classList.toggle("wk-off", !!S.sub && n.dataset.run !== S.sub);  // 行放好以后再定显隐
  renderDock(list, many);
  renderSub(list);
}

function renderDock(list, many) {
  const run = S.run, show = !PHONE && many && !S.sub && !!run?.data && active(run.data);
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  dock.hidden = !show;
  if (!show) { dock.dataset.html = ""; return; }
  const w = workerOf(list, run.id);
  const steps = run.data.steps.slice(run.base || 0).slice(-DOCK_STEPS);
  const card = cardHtml({ ...run, base: 0, data: { ...run.data, steps } });
  const html = `<div class="wk-dock-h"><span>${esc(w?.icon || "✦")}</span><b title="${esc(w?.title || "帮手")}">${esc(w?.title || "帮手")}</b><em>${run.data.status === "waiting" ? "在等你回答" : "正在做"}</em><button class="wk-all" type="button" data-ui="nav" data-wk-open="${esc(run.id)}">看全过程 ›</button></div><div class="assist-card">${card}</div>`;
  if (dock.dataset.html !== html) { dock.dataset.html = html; dock.innerHTML = html; }
  if (keep) body.scrollTop = body.scrollHeight;  // 进行区高了一点：聊天停在最底下的照样贴着底
}

function renderSub(list) {
  subHead.hidden = !S.sub;
  if (!S.sub) return;
  const run = S.runs[S.sub], w = workerOf(list, S.sub) || workerOf(S.workers, S.sub);
  const html = `<button class="wk-back" type="button" data-ui="nav" data-wk-back>‹ 全部</button><span>${esc(w?.icon || "✦")}</span><b>${esc(run ? rowTitle(w, run) : w?.title || "帮手")}</b><small data-sub-sec></small>`;
  if (subHead.dataset.html !== html) { subHead.dataset.html = html; subHead.innerHTML = html; }
  if (run?.data) subHead.querySelector("[data-sub-sec]").textContent = spanText(secOf(run));
}

export function openSub(id) {
  const w = S.workers.find((x) => runOf(x) === id);
  S.sub = id;
  for (const x of S.stay.values()) if (runOf(x) === id) x.seen = true;
  if (w && !w.focus) focusWorker(w.id); else renderStrip();
  body.scrollTop = body.scrollHeight;
}
export function closeSub() {
  S.sub = null;
  S.stay.clear();  // 看过程时做完的都收掉：回答本来就在主聊天里
  lookAtBusy();
  renderStrip();
  body.scrollTop = body.scrollHeight;
}
assist.addEventListener("click", (e) => {
  const open = e.target.closest("[data-wk-open]");
  if (open) { openSub(open.dataset.wkOpen); return; }
  if (e.target.closest("[data-wk-back]")) closeSub();
});
setInterval(() => {  // 每秒只换秒数，不重画（重画会打断转圈）
  if (dock.hidden && subHead.hidden && !body.querySelector(".wk-line")) return;
  const t = dock.querySelector("[data-sec]");
  if (t && S.run) t.textContent = spanText(secOf(S.run));
  for (const row of body.querySelectorAll(".wk-line")) {
    const run = S.runs[row.dataset.run], s = row.querySelector("[data-row-sec]");
    if (run && s) s.textContent = spanText(secOf(run));
  }
  const s = subHead.querySelector("[data-sub-sec]"), run = S.runs[S.sub];
  if (s && run?.data && active(run.data)) s.textContent = spanText(secOf(run));
}, 1000);
