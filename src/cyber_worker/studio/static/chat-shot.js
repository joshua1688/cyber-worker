// 聊天截图：拿记录 → 用助手窗口同一套画法 → 去掉没选的 → 截第 page 张的第 piece 段（后台接成一张长图）
import { S } from "./assistant/core.js";
import { assist, body } from "./assistant/dom.js";
import { renderHead } from "./assistant/header.js";
import { me } from "./assistant/core.js";
import { start } from "./assistant/older.js";
import { partsIn } from "./assistant/chat-parts.js";

const TALL = 20000;  // 一张最多这么高（页面像素，图是它的两倍）：再长，手机和聊天软件常常打不开、发不出去
const PIECE = 2400;  // 一次截多高，后台接起来
const at = (key) => Number(new URLSearchParams(location.search).get(key)) || 0;
const page = at("page"), piece = at("piece");
const report = (row) => window.webkit?.messageHandlers?.cw?.postMessage(row);
const loaded = (img) => img.complete ? null : new Promise((r) => { img.onload = img.onerror = r; });

// 上下都没东西的时间行不要
function tidyTimes() {
  for (const t of body.querySelectorAll(".assist-time")) {
    const next = t.nextElementSibling;
    if (!next || next.classList.contains("assist-time")) t.remove();
  }
}
// 按高度分成几张：只在两条之间断开；一条自己就超过的，单独一张
function split() {
  const pages = [[]];
  let top = null;
  for (const n of [...body.children]) {
    const r = n.getBoundingClientRect();
    if (!r.height) continue;
    top ??= r.top;
    if (r.bottom - top > TALL && pages.at(-1).length) { pages.push([]); top = r.top; }
    pages.at(-1).push(n);
  }
  return pages;
}

async function draw() {
  const job = await fetch(`/api/chat-shot/${encodeURIComponent(location.hash.slice(1))}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!job) return report({ error: "no job" });
  if (job.persona) localStorage.setItem("cw.persona", JSON.stringify(job.persona));
  assist.hidden = false;
  document.body.append(assist);
  renderHead(me(), false);
  body.innerHTML = "";
  S.restoring = true;  // 直接画好：不打字、不响
  start({ items: job.items, more: false });
  S.restoring = false;
  const keep = new Set(job.keys);
  for (const p of partsIn(body)) if (!keep.has(p.key)) p.nodes.forEach((n) => n.remove());
  tidyTimes();
  body.querySelectorAll("img").forEach((i) => { i.loading = "eager"; });
  await Promise.all([...body.querySelectorAll("img"), ...assist.querySelectorAll(".assist-head img")].map(loaded));
  await document.fonts.ready;
  await new Promise((r) => setTimeout(r, 150));  // 排版落定（后台网页的窗口看不见，requestAnimationFrame 不走）
  const pages = split(), plan = [];
  let tall = 0;
  pages.forEach((nodes, i) => {  // 每张自己多高、分几段：轮流只留这一张量一次
    pages.forEach((other, k) => other.forEach((n) => { n.style.display = k === i ? "" : "none"; }));
    const h = Math.ceil(assist.getBoundingClientRect().height);
    plan.push(Math.ceil(h / PIECE));
    if (i === page) tall = h;
  });
  pages.forEach((other, k) => other.forEach((n) => { n.style.display = k === page ? "" : "none"; }));
  assist.style.height = `${tall}px`;
  assist.style.top = `${-piece * PIECE}px`;
  document.body.style.cssText = "overflow:hidden;height:100vh";
  await new Promise((r) => setTimeout(r, 50));
  document.body.dataset.ready = "1";
  report({ plan });
  report({ snap: { x: 0, y: 0, w: assist.offsetWidth, h: Math.min(PIECE, tall - piece * PIECE) } });
}
draw().catch((e) => report({ error: String(e) }));
