// 聊天记录实时同步：手机、另一个标签页、聊天软件里说的，开着的每一页都马上有；切回来、断线重连时补上漏掉的
import { active, S, SCENE } from "./core.js";
import { body } from "./dom.js";
import { follow } from "./follow.js";
import { addQueued, addRun, redrawChat } from "./history.js";
import { fillIn } from "./older.js";
import { onState } from "./run.js";
import { onOther } from "./workers.js";

const WS_GRACE_MS = 3000;  // 做完了、状态通道还开着：先等它推来（带着直播窗的样子），过了这么久还没到就按记录收尾
const SETTLE_MS = 500;  // 等一下再对：推来的卡片、这一页自己发的那句先画完
let timer = 0, ready = false, busy = false, boot = "";
const ended = new Map();  // 记录里已经做完、页面上还在转的：什么时候发现的

function later(wait = SETTLE_MS) {
  if (!ready) return;
  clearTimeout(timer);
  timer = setTimeout(check, wait);
}
const settle = (run, d) => (run === S.run ? onState : onOther)(d);
// 状态通道断在半路（手机切后台、工作室重启）时，做完的消息会漏掉，那一行就一直「思考中」：按记录收尾
function closeEnded(items) {
  let waiting = false;
  for (const { kind, run } of items) {
    const mine = kind === "run" && S.runs[run.id];
    if (!mine || !active(mine.data)) { if (run) ended.delete(run.id); continue; }
    if (!ended.has(run.id)) ended.set(run.id, Date.now());
    if (S.ws && Date.now() - ended.get(run.id) < WS_GRACE_MS) { waiting = true; continue; }
    ended.delete(run.id);
    settle(mine, run);
  }
  return waiting;
}
// 工作室重启过：重启前在做、记录里又没有的那些没做完，不会再有消息来
function closeLost(items, before) {
  const known = new Set(items.map((e) => (e.kind === "run" ? e.run.id : e.id)));
  for (const run of before) {
    if (active(run.data) && !known.has(run.data.id)) settle(run, { ...run.data, status: "failed", error: "工作室重启了，这件事没做完", hint: "要的话再说一遍" });
  }
}
async function check() {
  if (busy || S.posting || S.redrawing) { later(); return; }
  busy = true;
  const before = Object.values(S.runs).filter((r) => active(r.data));
  try {
    const r = await fetch("/api/assistant/transcript");
    if (!r.ok) return;
    const page = await r.json();
    if (S.posting || S.redrawing) { later(); return; }  // 取的这会儿你又说话了：画好再对
    const waiting = closeEnded(page.items);
    if (boot && page.boot !== boot) closeLost(page.items, before);
    boot = page.boot;
    if (waiting) later(WS_GRACE_MS);
    if (!fillIn(page, drawQueued)) await redrawChat();
    showQueued(page.queued || []);
  } catch { /* 连不上：重连时再对 */ } finally { busy = false; }
}
// 这一页说的、排着队的那句，轮到时没跟上就已经做完了：接在那句下面，不另画一遍
function drawQueued(e) {
  const text = e.kind === "run" ? e.run.text : "";
  if (!text || !S.queue.some((q) => q.text === text) && S.queue.map((q) => q.text).join("\n") !== text) return false;
  addRun(e.run.id, text, { ...e.run, status: "running" }, false);
  onOther(e.run);
  return true;
}

// 别处说的、还排着队的（刷新前自己说的也算）：接在最后，标「排队中」
export function showQueued(list) {
  const near = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  const started = Object.values(S.runs).filter((r) => active(r.data)).flatMap((r) => [r.data.text, ...(r.data.text || "").split("\n")]);
  const have = [...S.queue.map((q) => q.text), ...started];
  for (const { text, video } of list) {
    const at = have.indexOf(text);
    if (at >= 0) { have.splice(at, 1); continue; }  // 已经有了；一样的话说了两遍就是两条
    addQueued(text, "", video);
  }
  // 两边差不多同时说的：每一页都照后台的先后排
  const rest = [...S.queue], ordered = list.map((x) => rest.splice(rest.findIndex((q) => q.text === x.text) >>> 0, 1)[0]).filter(Boolean);
  if (rest.length || ordered.every((q, i) => q === S.queue[i])) { if (near) body.scrollTop = body.scrollHeight; return; }
  S.queue = ordered;
  ordered.forEach((q) => body.append(...q.nodes));
  if (near) body.scrollTop = body.scrollHeight;
}

export function startCatchUp() {  // 第一次把记录画完以后才开始对
  if (SCENE || ready) return;
  ready = true;
  connectEvents((ev) => {
    if (ev.type !== "transcript") return;
    if (ev.kind !== "active") later();
    else if (!document.hidden && !active(S.run?.data)) follow();  // 别处刚说的一件：马上跟上，不等下一次询问
  }, () => later());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { later(); if (!active(S.run?.data)) follow(); } });
  later();
}
