// 聊天记录往上翻：离顶上还有两屏就去取更早的一页接在上面，正在看的那条不动；隔得久的两条之间写上时间
import { el, S, SCENE } from "./core.js";
import { body } from "./dom.js";
import { draw } from "./history.js";

const AHEAD = 2;            // 离顶上还有几屏就去取
const GAP = 5 * 60;         // 隔多久（秒）写一次时间
const WAIT_MS = 15000;      // 多久没取到算失败
const QUOTE_MAX = 120;      // 找引用的原话时最多拿多少字去找
const WEEK = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];

let cursor = "";            // 已经画出来的最早一条的编号
let more = false, busy = null, failed = false;  // busy：正在取的那一次（Promise）
let round = 0;              // 清空、重画一次加一：还在路上的那一页作废
let first = null;           // 最上面那条：{when, mark}，接上更早的以后可能不用再写时间
let lastAt = 0;             // 最底下那条什么时候结束的
const shown = new Set();    // 画过的：正在做的那件做完后又出现在更早的一页里，不画第二遍
const top = el(`<div class="assist-older" hidden></div>`);

// 今天 17:07 / 昨天 17:07 / 星期二 17:07 / 12月3日 17:07 / 2025年12月3日 17:07
export function timeText(when, now = new Date()) {
  const d = new Date(when * 1000), hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const days = Math.round((day(now) - day(d)) / 86400000);
  if (days <= 0) return hm;
  if (days === 1) return `昨天 ${hm}`;
  if (days < 7) return `${WEEK[d.getDay()]} ${hm}`;
  return `${d.getFullYear() === now.getFullYear() ? "" : `${d.getFullYear()}年`}${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}
const markEl = (when) => el(`<div class="assist-time">${timeText(when)}</div>`);
const endOf = (e) => e.when + (e.end ? Math.max(0, e.end - e.at) : 0);

// 现在说的这句：离上一条久了先写一行时间
export function stampNow() {
  const now = Date.now() / 1000;
  if (lastAt && now - lastAt > GAP) body.append(markEl(now));
  lastAt = now;
}
export function touched() { lastAt = Date.now() / 1000; }  // 一件事刚做完：从这时候算隔了多久

// 按先后画一页：每条之前看看要不要写时间。返回这一页最上面那条和最后一条结束的时间
function drawPage(items, latest) {
  let before = 0, head = null;
  for (const e of items) {
    const key = e.kind === "run" ? e.run.id : e.id;
    if ((key && shown.has(key)) || (e.kind === "run" && S.runs[key])) continue;
    shown.add(key);
    let mark = null;
    if (e.when && e.when - before > GAP) { mark = markEl(e.when); body.append(mark); }
    const last = body.lastChild;
    draw(e, latest && e === items[items.length - 1]);
    const head = last ? last.nextSibling : body.firstChild;
    if (head?.dataset) { head.dataset.entry = e.id; head.dataset.when = e.when || ""; }
    if (e.when) { head ||= { when: e.when, mark }; before = endOf(e); }
  }
  return { head, end: before };
}

// 这一页自己画过的一条（推来的卡片、发出去得到的回话）：对记录时不再画
export function saw(id) { if (id) shown.add(id); }
const keyOf = (e) => (e.kind === "run" ? e.run.id : e.id);
const drawn = (e) => shown.has(keyOf(e)) || (e.kind === "run" && !!S.runs[e.run.id]);
const nodeOf = (e) => body.querySelector(e.kind === "run" ? `[data-run="${CSS.escape(e.run.id)}"]` : `[data-entry="${CSS.escape(e.id)}"]`);

// 拿最新的一页对一遍：别处（手机、另一个标签页、聊天软件）说的、这一页没看到的，按先后补进来，正在看的地方不动。
// 漏得太多、一页接不上时返回 false（整个重画）。drawQueued：排着队的那句轮到了、做完了，在原来的位置画
export function fillIn(page, drawQueued) {
  const items = page.items.filter((e) => e.kind !== "active");
  const lost = items.filter((e) => !drawn(e));
  if (!lost.length) return true;
  if (page.more && lost.length === items.length) return false;
  const near = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  body.querySelector(".assist-empty")?.remove();
  keepPlace(() => items.forEach((e, i) => {
    if (drawn(e)) return;
    shown.add(keyOf(e));
    if (drawQueued(e)) return;
    const next = items.slice(i + 1).map(nodeOf).find(Boolean);  // 后面那条已经在了：插在它前面
    const last = body.lastChild;
    S.restoring = true;
    try {
      if (!next && e.when && e.when - lastAt > GAP) body.append(markEl(e.when));
      draw(e, i === items.length - 1);
    } finally { S.restoring = false; }
    const nodes = [];
    for (let n = last ? last.nextSibling : body.firstChild; n; n = n.nextSibling) nodes.push(n);
    const head = nodes.find((n) => !n.classList?.contains("assist-time"));
    if (head) { head.dataset.entry = e.id; head.dataset.when = e.when || ""; }
    if (next) { nodes.forEach((n) => { n.isOlder = true; }); next.before(...nodes); }
    if (e.when) lastAt = Math.max(lastAt, endOf(e));
  }));
  if (near) body.scrollTop = body.scrollHeight;
  return true;
}

// 打开、清空、撤销以后：从最新的一页重新开始
export function reset() { round++; cursor = ""; more = failed = false; busy = null; first = null; lastAt = 0; shown.clear(); top.remove(); }
export function start(page) {
  reset();
  const { items = [] } = page;
  const got = drawPage(items, true);
  first = got.head;
  lastAt = got.end;
  cursor = items.find((e) => e.kind !== "active")?.id || "";
  more = !!page.more && !SCENE;
  body.prepend(top);
  top.hidden = true;
  requestAnimationFrame(check);
}

function say(state) {
  top.hidden = !state;
  top.innerHTML = { loading: `<i class="assist-spin sm" role="status" aria-label="正在加载更早的消息"></i>`,
    failed: `<button type="button" data-ui="nav">没加载出来，点一下重试</button>`, end: `<span>没有更早的了</span>` }[state] || "";
}
top.addEventListener("click", (e) => { if (e.target.closest("button")) { failed = false; load(); } });

function check() {
  if (more && !busy && !failed && !S.sub && body.clientHeight && body.scrollTop < body.clientHeight * AHEAD) load();
}
body.addEventListener("scroll", throttle(check), { passive: true });
new ResizeObserver(check).observe(body);  // 窗口刚打开、变高了

function load(quote = "", limit = 0) {
  const mine = round;
  const one = (async () => {
    keepPlace(() => say("loading"));
    let page = null;
    try {
      const r = await fetch(`/api/assistant/transcript?${new URLSearchParams({ before: cursor, ...(quote && { quote }), ...(limit && { limit }) })}`, { signal: AbortSignal.timeout(WAIT_MS) });
      if (r.ok) page = await r.json();
    } catch { /* 连不上：下面显示重试 */ }
    if (mine !== round) return null;
    busy = null;
    if (!page) { failed = true; keepPlace(() => say("failed")); return null; }
    failed = false;
    if (quote && !page.items.length) { keepPlace(() => say("")); return page; }  // 原话不在了：照旧能接着往上翻
    more = page.more;
    cursor = page.items[0]?.id || cursor;
    keepPlace(() => { prepend(page.items); say(more ? "" : "end"); });
    requestAnimationFrame(check);
    return page;
  })();
  busy = one;
  return one;
}

// 换页前看的那条在更早的几页里：接着往上取，直到 find 找到。取不到、没有更早的了返回 null
const REACH_PAGES = 100;
const REACH_SIZE = 100;     // 要翻很远：一次多取些
export async function reach(find) {
  const mine = round;
  for (let i = 0; i < REACH_PAGES && mine === round; i++) {
    while (busy) await busy;
    const got = find();
    if (got || !more) return got;
    if (!await load("", REACH_SIZE)) return null;
  }
  return null;
}

// 点了引用、原话还没翻出来：从库里找到它，中间的一起接上。find：在画出来的里面找。找不到返回 null
let seeking = false;
export async function seek(words, find) {
  if (seeking) return null;
  seeking = true;
  const mine = round;
  try {
    while (busy) await busy;
    let got = find();
    while (!got && more && mine === round) {
      const page = await load(words.replace(/…$/, "").slice(0, QUOTE_MAX));
      if (mine !== round) return null;
      if (!page) { toast("没加载出来，再点一次试试", true); return null; }
      if (!page.items.length) break;
      got = find();
    }
    if (!got) toast("找不到这句原话了", "info");
    return got;
  } finally { seeking = false; }
}

// 在上面加东西：看着的那条留在原处
function keepPlace(change) {
  const edge = body.getBoundingClientRect().top;
  // 时间行不拿来定位：接上更早的以后它可能去掉
  const anchor = [...body.children].find((n) => n !== top && !n.classList.contains("assist-time") && n.getClientRects().length && n.getBoundingClientRect().bottom > edge);
  const was = anchor?.getBoundingClientRect().top;
  const atEnd = body.scrollHeight - body.scrollTop - body.clientHeight < 2;
  const from = body.scrollTop;
  change();
  body.scrollTop = from;
  if (atEnd) body.scrollTop = body.scrollHeight;
  else if (S.jumping?.isConnected) S.jumping.scrollIntoView({ block: "center" });
  else if (anchor) body.scrollTop = from + anchor.getBoundingClientRect().top - was;
}

// 各种消息都是往最后加的：先照样画在最后，再整段挪到最上面（同一拍里做完，看不到中间的样子）
function prepend(items) {
  const last = body.lastChild;
  S.restoring = true;
  S.oldFrom = last;  // 引用找原话：只在这一页里找
  let got;
  try { got = drawPage(items, false); } finally { S.restoring = false; S.oldFrom = null; }
  const nodes = [];
  for (let n = last.nextSibling; n; n = n.nextSibling) nodes.push(n);
  nodes.forEach((n) => { n.isOlder = true; });  // 不算「新消息」
  top.after(...nodes);
  if (first?.mark && got.end && first.when - got.end <= GAP) first.mark.remove();  // 接上以后离得近：这行时间不用了
  first = got.head || first;
}
