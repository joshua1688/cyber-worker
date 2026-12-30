// 直播窗里的「终端」：派给别的智能体的活没有屏幕画面，这里把它说的话、跑的命令和输出、改的行照原样一行行放出来
// （内容全是它自己发来的，infra/agents/terminal.py；Codex 的输出实时到，Claude Code 一条命令跑完才给）。只能看，要插话在聊天里说。
import { start } from "./composer.js";
import { active, afterSync, el, esc, PHONE, S, SCENE, SHOT, WORKER } from "./core.js";
import { live } from "./dom.js";
import { diffHtml } from "./diff-view.js";
import { MIN_LIVE_W, placeLive, room } from "./layout.js";
import { sync } from "./window.js";

const EVERY = 350;      // 隔这么久问一次有没有新的
const TAIL = 14;        // 跑完的命令输出长过这么多行：先只留最后几行
const NEAR = 60;        // 离底部这么近就算在底部：新的来了跟着滚
const box = el(`<div class="agent-term" hidden><div class="at-head"></div><div class="at-body" tabindex="0" role="log" aria-label="它干活的过程"></div><div class="at-ask" hidden></div></div>`);
const head = box.querySelector(".at-head"), log = box.querySelector(".at-body"), asks = box.querySelector(".at-ask");
const gone = new Set();     // 过程没留下来的（工作室重启过）
let card = null, v = 0, timer = 0, busy = false, over = false, opened = "";
let blocks = new Map(), unfolded = new Set();

const span = (s) => s < 60 ? `${Math.round(s)} 秒` : `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`;
const STATE = { wait: "等你", done: "做完了", stopped: "停下了", failed: "没做成" };
function drawHead() {
  const run = card.state === "run" && !over;
  const secs = run || card.state === "wait" ? Math.max(0, Date.now() / 1000 - card.began) : card.secs;
  const html = `<span class="ag-logo"><img src="/static/providers/${esc(card.icon)}.svg" alt=""></span><b>${esc(card.title)}</b><span>${esc(card.folder)}</span><em class="${run ? "run" : card.state}">${run ? "" : `${STATE[card.state] || ""} · `}${span(secs)}</em>`;
  if (head.innerHTML !== html) head.innerHTML = html;
}
// 在等你点头的那条还没跑
const last = () => [...blocks.values()].filter((b) => b.state === "run").pop();
const going = (b) => (card.state === "wait" && b === last() ? "等你点头" : `正在跑 · ${span(b.secs)}`);
const outOf = (b) => {
  const text = b.out.replace(/\n+$/, "");
  if (!text) return "";
  const lines = text.split("\n"), hide = b.state !== "run" && !unfolded.has(b.id) ? lines.length - TAIL : 0;
  return `${hide > 1 ? `<button type="button" data-ui="toggle" data-more="${b.id}">前面还有 ${hide} 行</button>` : ""}<pre>${esc((hide > 1 ? lines.slice(hide) : lines).join("\n"))}</pre>`;
};
function html(b) {
  if (b.k === "say") return `<p class="say">${esc(b.text.trim())}</p>`;
  const files = b.lines.map(([path, rows]) => diffHtml(path, rows)).join("");
  const end = b.state === "run" ? `<p class="now"><i></i>${going(b)}</p>` : b.state === "refused" ? `<p class="no">你没同意，没做</p>` : b.state === "stopped" ? `<p class="no">停下了</p>` : "";
  return b.k === "cmd" ? `<p class="cmd"><i>$</i>${esc(b.text)}</p>${outOf(b)}${end}` : `<p class="do">${esc(b.text)}</p>${files}${outOf(b)}${b.state === "refused" ? end : ""}`;
}
function put(b) {
  let n = log.querySelector(`[data-b="${b.id}"]`);
  if (!n) log.append(n = el(`<div class="at-b" data-b="${b.id}"></div>`));
  n.innerHTML = html(b);
}
const atEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < NEAR;
function thinking() {  // 没有命令在跑：写明它在想，不让人以为停了
  const on = !over && card.state === "run" && ![...blocks.values()].some((b) => b.state === "run");
  let n = log.querySelector(".at-think");
  if (!on) { n?.remove(); return; }
  n ||= el(`<p class="now at-think"><i></i>正在想下一步</p>`);
  if (log.lastChild !== n) log.append(n);
}
function drawAsk() {
  const d = S.run?.data, on = card.state === "wait" && d?.status === "waiting" && d.options?.length;
  asks.hidden = !on;
  if (!on) { asks.dataset.q = ""; return; }
  const key = JSON.stringify([last()?.text, d.options.map((o) => o.title)]);
  if (asks.dataset.q === key) return;
  asks.dataset.q = key;
  asks.innerHTML = `<span>${last() ? `它想做上面这一步：<b>${esc(last().text.split("\n")[0].slice(0, 80))}</b>` : "它在等你点头"}</span>${d.options.map((o, i) => `<button type="button" class="btn sm${o.danger ? " danger" : i ? "" : " primary"}" data-ui="pick" data-answer="${esc(o.title)}">${esc(o.title)}</button>`).join("")}`;
}
async function pull() {
  clearTimeout(timer);
  timer = 0;
  if (!card || busy) return;
  const id = card.term;
  busy = true;
  const got = await fetch(`/api/agents/terminal/${id}?since=${v}`).then((r) => (r.ok ? r.json() : r.status === 404 ? null : { blocks: [], v, over })).catch(() => ({ blocks: [], v, over }));
  busy = false;
  if (card?.term !== id) return void pull();
  if (!got) { gone.add(id); sync(); return; }
  const stick = atEnd();
  v = got.v;
  over = got.over;
  for (const b of got.blocks) { blocks.set(b.id, b); put(b); }
  if (got.first) for (const k of [...blocks.keys()]) if (k < got.first) { blocks.delete(k); log.querySelector(`[data-b="${k}"]`)?.remove(); }
  for (const b of blocks.values()) if (b.state === "run" && b.k === "cmd" && !got.blocks.includes(b)) { b.secs += EVERY / 1000; const n = log.querySelector(`[data-b="${b.id}"] .now`); if (n) n.lastChild.textContent = going(b); }
  thinking();
  drawHead();
  drawAsk();
  if (stick) log.scrollTop = log.scrollHeight;
  if (!over && !box.hidden) timer = setTimeout(pull, EVERY);
}

// 正看着的这件事派了活、手上又没有屏幕画面：直播窗放终端
function layout() {
  const d = S.run?.data;
  const c = (d?.cards || []).filter((x) => x.kind === "agent" && x.term && !gone.has(x.term)).pop();
  const going = !!c && active(d) && (c.state === "run" || c.state === "wait");
  if (going && opened !== c.term) {  // 刚派出去：和开虚拟屏一样自己弹出来（你收起过、放不下就不弹）
    opened = c.term;
    if (!S.liveOpen && !S.liveClosedByUser && !d.quiet && room() >= MIN_LIVE_W) { S.liveOpen = true; queueMicrotask(sync); }
  }
  const show = !!c && S.liveOpen && (going || !d.live);
  const was = S.term;
  S.term = show;  // 做完了也留着（live-view.js hideLive），往上翻能看全过程
  live.classList.toggle("term", show);
  if (show !== !!was && S.liveOpen) placeLive();
  box.hidden = !show;
  if (!show) { clearTimeout(timer); timer = 0; card = c && card?.term === c.term ? c : null; return; }
  const other = card?.term !== c.term || !log.childElementCount;
  card = c;
  if (other) { v = 0; over = false; blocks = new Map(); unfolded = new Set(); log.replaceChildren(); }
  const stick = atEnd();
  drawHead();
  drawAsk();
  thinking();
  if (stick) log.scrollTop = log.scrollHeight;  // 问你的那一条冒出来会挤矮上面：还是停在最后
  if (other) { clearTimeout(timer); timer = 0; }
  if (!over && !busy && !timer) timer = setTimeout(pull, other ? 0 : EVERY);  // 状态来得比它勤：已经约好了就不改时间，不然永远轮不到
}
if (!PHONE && !SCENE && !SHOT && !WORKER) {
  live.querySelector(".live-head").after(box);
  afterSync.push(layout);
  box.addEventListener("click", (e) => {
    const more = e.target.closest("[data-more]"), a = e.target.closest("[data-answer]");
    if (more) { const id = Number(more.dataset.more); unfolded.add(id); put(blocks.get(id)); }
    if (a) { asks.hidden = true; start(a.dataset.answer); }
  });
}
