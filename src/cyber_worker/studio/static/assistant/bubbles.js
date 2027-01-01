// 它的回话：分成几条气泡一个字一个字打出来、引用你的原话、排版好的结果、问模型的那一下
import { blocksHtml } from "./blocks.js";
import { place } from "./chain.js";
import { el, esc, me, S } from "./core.js";
import { body } from "./dom.js";
import { over } from "./goal.js";
import { refreshHead } from "./header.js";
import { isRich, parse, plainOf } from "./markdown.js";
import { pinTop } from "./scroll.js";
import { STICKER_MARK, STICKER_WAIT, stickerAfter, stickerEl } from "./stickers.js";
import { calmMotion } from "./window.js";
// 像真人连着发几条：回答里空一行就是下一条，一条一个气泡，上一条打完停一下再发下一条（split）。
// 最多 BUBBLES 条（后台按话量最多拆 6 条，再加一条改错字），多的并进最后一条；它问你的问题、出错和停下的说明不拆。
// 两条之间停多久看下一条多长：像在打下一条，一个字补发得快
const BUBBLES = 7;
const bubbleGap = (next) => {
  const n = [...next.replace(/\s/g, "")].length;
  return n <= 1 ? 150 + Math.random() * 100 : Math.min(900, 200 + n * 20) * (0.85 + Math.random() * 0.3);
};
// most：最多几条。干活的结果不限（要点多就一条一个，话量只管每条说得多简短）；闲聊最多 BUBBLES 条
const LIST_ITEM = /^\s*(?:\d+[.、．)）]|[-•·*]\s)/;  // 清单的一条：编号或项目符号开头
export const bubbles = (text, most = BUBBLES) => {
  // 连着的清单条目合成一个气泡（一眼看全，不刷屏）；开头、结尾的话各自一个
  const parts = text.split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean)
    .reduce((out, x) => {
      if (LIST_ITEM.test(x) && out.length && LIST_ITEM.test(out[out.length - 1])) out[out.length - 1] += `\n${x}`;
      else out.push(x);
      return out;
    }, []);
  return parts.length > most ? [...parts.slice(0, most - 1), parts.slice(most - 1).join("\n")] : parts;
};
// 全屏窗口（另一个页面）盖在这一页上面、或者这一页看不见时：同一段回答那边在打，这边不再打一遍、不再响一遍；
// 回到这一页时，还没打完的直接整段出来（被盖住时计时器被放慢，回来会像又打了一遍）
const typers = new Set();
export const quiet = () => document.hidden || !!S.covered;
// 全屏窗口没了（按 Esc、被关掉、工作室重启带走了）这一页不一定收到焦点：以为还被盖着就一直不出声。
// 盖着的期间隔 COVER_CHECK_MS 问一次后台它还在不在，不在了就当没盖着
const COVER_CHECK_MS = 2000;
async function checkCover() {
  if (!S.covered) return;
  try {
    const r = await fetch("/api/assistant/cover");
    if (r.ok && !(await r.json()).open) { S.covered = false; finishTyping(); }
  } catch { /* 问不到：下次再问 */ }
}
export function watchCover() {
  clearInterval(S.coverTimer);
  S.coverTimer = setInterval(() => { if (S.covered) checkCover(); else clearInterval(S.coverTimer); }, COVER_CHECK_MS);
}
const finishTyping = () => [...typers].forEach((f) => f());
addEventListener("focus", () => { if (S.covered) { S.covered = false; finishTyping(); } });
document.addEventListener("visibilitychange", () => { if (!document.hidden) finishTyping(); });
// 一条开头几行「> 原话」：聊天里真有这句（你或它自己说过的）就是引用回复，照 QQ 画在气泡里上方，点了跳回原消息；
// 找不到出处就是普通引文（网页、文档里的原话），画成一段引用，不写是谁说的
const QUOTED = /^(?:>[^\n]*(?:\n|$))+/;
const JUMP_MS = 1000;
const flat = (t) => (t || "").replace(/\s+/g, "");
function quoteOf(part) {
  const m = part.match(QUOTED);
  if (!m) return [null, part];
  return [m[0].split("\n").map((l) => l.replace(/^>\s?/, "")).join("\n").trim(), part.slice(m[0].length).trim()];
}
// 被引用的那条：从最近往前找你说的、它说的气泡里含这句的
// before：只找这条前面的（它自己引着这句，不能找到自己）
export function quoted(q, before = null) {
  const want = flat(q.replace(/…$/, ""));
  const all = [...body.querySelectorAll(".assist-you, .assist-result.bub, .assist-result.quotable")];
  const list = before ? all.slice(0, all.indexOf(before))
    : S.oldFrom ? all.filter((n) => S.oldFrom.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING) : all;
  return want ? list.reverse().find((n) => flat(saidIn(n)).includes(want)) : null;
}
// 结果卡片（或其中一条）上的字：一块一行，表格一行里的格子用制表符隔开；序号、按钮上的字不算
const NOT_SAID = ".ui-copy, .ui-more, .ui-av, .va-no";
export function cardText(n) {
  const boxOf = (t) => {
    let p = t.parentElement;
    while (p !== n && getComputedStyle(p).display === "inline") p = p.parentElement;
    return p;
  };
  const walk = document.createTreeWalker(n, NodeFilter.SHOW_TEXT);
  let out = "", box = null;
  for (let t = walk.nextNode(); t; t = walk.nextNode()) {
    if (!t.data.trim() || t.parentElement.closest(NOT_SAID)) continue;
    const now = boxOf(t), row = now.closest("tr");
    if (box && now !== box) out += row && row === box.closest("tr") ? "\t" : "\n";
    out += t.data.replace(/\s+/g, " ");
    box = now;
  }
  return out;
}
// 这个气泡、这张卡片自己说的话，不算里面引用的那句
export const saidIn = (n) => n.matches(".quotable") ? cardText(n) : n.querySelector(".tx")?.textContent
  ?? [...n.childNodes].filter((x) => !x.classList?.contains("assist-quote")).map((x) => x.textContent).join("");
// far：刚从很早以前接上来的，直接到位，不一路滚过去
export function jumpTo(src, far = false) {
  if (!src?.isConnected) return;
  src.scrollIntoView({ block: "center", behavior: far || calmMotion() ? "auto" : "smooth" });
  // 滚到一半时上面又接上了更早的，滚动会断：接上以后（older.js）再对一次
  S.jumping = src;
  setTimeout(() => { if (S.jumping === src) S.jumping = null; }, JUMP_MS);
  src.classList.remove("assist-flash");
  void src.offsetWidth;  // 再点一次也重新闪
  src.classList.add("assist-flash");
  src.addEventListener("animationend", () => src.classList.remove("assist-flash"), { once: true });
}
function quoteEl(q) {
  const src = quoted(q);
  if (!src) {
    const cite = el(`<blockquote class="assist-cite"></blockquote>`);
    cite.textContent = q;
    return cite;
  }
  const who = src.classList.contains("assist-you") ? "你" : me()?.name || "助手";
  const b = el(`<button type="button" class="assist-quote" data-ui="nav" title="跳到原消息"><b>${esc(who)}</b><span>${esc(q)}</span><i aria-hidden="true">⤒</i></button>`);
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    jumpTo(src);
  });
  return b;
}
// stk：这句配的表情包。回答里单独一条 [表情包] 是放图的位置（模型看语境定：前、中、后），打字打到那里再放；
// 没写位置就放在最后（stickerAfter）
const AFTER_STICKER_MS = 1100;  // 甩完图，过一会儿才接着打下一句
// 长结果已经全写好了，不让人等：不管多长，REVEAL_MS 左右一块块淡入完，停在第一行等人往下读。短的照旧一个字一个字打
const REVEAL_MS = 2000, REVEAL_STEP = 220, LONG_RESULT = 300;
export function note(text, cls = "", run = null, split = false, stk = null) {
  body.querySelector(".assist-empty")?.remove();
  // 干活的结果写了排版（小标题、列表、提示框、代码、表格）：整段一个气泡，照积木画，一块一块出来
  const rich = split === "all" && !cls && isRich(text);
  if (split === "all" && !cls && !rich) text = plainOf(text);  // 没排版的结果：零星的 **、# 去掉，不露符号
  const parts = rich ? [text] : split && !cls ? bubbles(text, split === "all" ? Infinity : BUBBLES) : [text];
  const swift = split === "all" && !cls && (rich || [...text].length > LONG_RESULT);  // 整块整块地出
  const pin = swift && !S.restoring ? pinTop() : null;
  const slotted = !!stk?.src && parts.includes(STICKER_MARK);
  const got = slotted && !S.restoring ? fetch(stk.src).then((r) => (r.ok ? r.blob() : null)).catch(() => null) : null;
  const asked = performance.now();
  const isSlot = (i) => slotted && parts[i] === STICKER_MARK;
  // 轮到放图：图好了马上放，没好最多等 STICKER_WAIT；等不到、你又说话了就把这个位置去掉
  const fill = (n) => {
    if (S.restoring) { n.replaceWith(stickerEl(stk.src, stk.alt, n.dataset.run)); return Promise.resolve(); }
    return Promise.race([got, new Promise((r) => setTimeout(() => r(null), STICKER_WAIT))]).then((blob) => {
      if (blob && (S.spokeAt || 0) <= asked) n.replaceWith(stickerEl(URL.createObjectURL(blob), stk.alt, n.dataset.run, stk.src));
      else n.remove();
      body.scrollTop = body.scrollHeight;
    });
  };
  // 先把位置都占好（还没轮到的藏着）：中间你又发了话，也不会插到这几条当中
  const bodies = parts.map((p, i) => (cls || isSlot(i) ? (isSlot(i) ? "" : p) : quoteOf(p)[1]));
  const nodes = parts.map((p, i) => {
    if (isSlot(i)) { const n = el(`<div class="assist-stk-slot" hidden></div>`); place(n, run); return n; }
    const n = el(`<div class="assist-result ${cls || "bub"}"></div>`);
    n.hidden = i > 0;
    place(n, run);
    if (rich) {  // 开头引用的是聊天里的原话才画成引用回复，否则那段引用是排版的一部分
      const [q, rest] = quoteOf(p);
      const reply = q && quoted(q);
      if (reply) n.append(quoteEl(q));
      n.classList.add("rich");
      const tx = el(`<div class="tx">${blocksHtml({ blocks: parse(reply ? rest : p) })}</div>`);
      tx.querySelectorAll(".ui-blocks > *").forEach((b) => { b.hidden = true; });
      n.append(tx);
    } else if (!cls) {
      const q = quoteOf(p)[0];
      if (q) n.append(quoteEl(q));
      n.append(el(`<span class="tx"></span>`));
    }
    return n;
  });
  const pieces = (n) => [...n.querySelectorAll(".tx > .ui-blocks > *")];
  const textOf = (n) => n.querySelector(".tx") || n;
  const all = () => nodes.forEach((n, i) => {
    if (isSlot(i)) { if (n.isConnected) fill(n); return; }
    n.hidden = false;
    if (rich) pieces(n).forEach((b) => { b.hidden = false; });
    else textOf(n).textContent = bodies[i];
  });
  const later = (over) => { if (stk && !slotted) stickerAfter(stk, run, over); return over; };  // 没写位置：放在最后
  if (cls || S.restoring || calmMotion() || quiet() || [...text].length < 2) {
    all();
    if (pin) pin.end(nodes[0]); else body.scrollTop = body.scrollHeight;
    return later(Promise.resolve());
  }
  let tick = 0, wait = 0, done = false, gap = false, keys = false, typed;
  const over = new Promise((r) => { typed = r; });  // 最后一条打完
  const gapOff = () => { if (gap) { gap = false; S.typeGap--; refreshHead(); } };
  const keysOn = (on) => { if (keys !== on) { keys = on; S.typeChars = (S.typeChars || 0) + (on ? 1 : -1); refreshHead(); } };  // 正在一个字一个字打
  const type = (i) => {
    gapOff();
    if (isSlot(i)) {  // 轮到放图的位置
      fill(nodes[i]).then(() => { if (done) return; if (i + 1 < nodes.length) wait = setTimeout(type, AFTER_STICKER_MS, i + 1); else { done = true; typers.delete(finish); typed(); } });
      return;
    }
    const n = nodes[i], chars = [...bodies[i]];
    let shown = 0;
    n.hidden = false;
    keysOn(true);
    if (rich) {  // 一块一块出来，不先露出半截标记
      const left = pieces(n), step = Math.min(REVEAL_STEP, REVEAL_MS / left.length);
      const next = () => {
        const b = left.shift();
        if (!b) { keysOn(false); done = true; pin.end(nodes[0]); typers.delete(finish); typed(); return; }
        b.hidden = false;
        b.classList.add("ui-in");
        pin.keep(nodes[0]);
        wait = setTimeout(next, left.length ? step : 0);
      };
      next();
      return;
    }
    if (swift) {  // 没排版的长结果：一条气泡一条气泡出来
      textOf(n).textContent = bodies[i];
      n.classList.add("ui-in");
      keysOn(false);
      pin.keep(nodes[0]);
      if (i + 1 < nodes.length) wait = setTimeout(type, Math.min(REVEAL_STEP, REVEAL_MS / nodes.length), i + 1);
      else { done = true; pin.end(nodes[0]); typers.delete(finish); typed(); }
      return;
    }
    tick = setInterval(() => {  // 25 毫秒一个字
      const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
      shown = Math.min(chars.length, shown + 1);
      textOf(n).textContent = chars.slice(0, shown).join("");
      if (keep) body.scrollTop = body.scrollHeight;
      if (shown < chars.length) return;
      clearInterval(tick);
      keysOn(false);
      if (i + 1 < nodes.length) {  // 下一条还在「输入」
        gap = true; S.typeGap = (S.typeGap || 0) + 1; refreshHead();
        wait = setTimeout(type, isSlot(i + 1) ? 300 : bubbleGap(bodies[i + 1]), i + 1);
      } else { done = true; typers.delete(finish); typed(); }
    }, 25);
  };
  const finish = () => {  // 一下子整段出来（切回这一页、点了气泡）：原来停在最新处就接着停在最新处，不被多出来的几行顶上去
    if (done) return;
    done = true; clearInterval(tick); clearTimeout(wait); gapOff(); keysOn(false);
    const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    all();
    if (pin) pin.end(nodes[0]); else if (keep) body.scrollTop = body.scrollHeight;
    typers.delete(finish);
    typed();
  };
  typers.add(finish);
  type(0);
  nodes.forEach((n) => n.addEventListener("click", finish, { once: true }));
  return later(over);
}
// 功能要用的小模型还没下（现在只有表情包）：在聊天里问一次。点了直接下或作罢，不经过模型；进度在 设置 › 功能组件
const MODEL_ASK = {
  stickers: { q: "这句挺适合配张表情包。发表情包要先下一个 23 MB 的小模型，下吗？",
    yes: ["下载，以后聊天配表情包", "23 MB，几秒钟"], no: ["先不用", "以后可以在 设置 › 功能组件 里下"],
    done: "好，在下了，下好就能发表情包", skip: "好，以后想要可以在 设置 › 功能组件 里下" },
};
export function modelAsk(id) {
  const a = MODEL_ASK[id];
  const n = el(`<div class="assist-result ask-opts"></div>`);
  if (!a) return n;
  n.innerHTML = `<p>${esc(a.q)}</p><div class="ao-opts">${[a.yes, a.no].map(([t, d], i) => `
    <button type="button" class="ao-opt" data-ui="pick" data-pick="${i}"><b>${i + 1}</b><span>${esc(t)}${i === 0 ? `<i class="ao-rec">推荐</i>` : ""}<small>${esc(d)}</small></span>${icon("chevron")}</button>`).join("")}</div>`;
  n.addEventListener("click", (e) => {
    const b = e.target.closest("[data-pick]");
    if (!b || !n.isConnected || !n.classList.contains("ask-opts")) return;
    const yes = b.dataset.pick === "0";
    // 收成一问一答：它问的那句、你挑的那项（你的一句），再回一句
    const [q, you, reply] = [el(`<div class="assist-result bub"></div>`), el(`<div class="assist-you"></div>`), el(`<div class="assist-result bub"></div>`)];
    q.textContent = a.q;
    you.textContent = (yes ? a.yes : a.no)[0];
    reply.textContent = yes ? a.done : a.skip;
    n.replaceWith(q, you, reply);
    body.scrollTop = body.scrollHeight;
    if (yes) fetch(`/api/models/${id}`, { method: "POST" }).catch(() => {});
  });
  return n;
}
// 回答的出处：平时只露一行「N 个来源」，点开是来源列表（每行前面是网站图标），点一条直接在新标签页打开那个网站。
// 图标直接从那个网站取（/favicon.ico，浏览器自己缓存），取不到换成按网站名配色的小圆点
const siteIcon = (c) => `<img class="ct-fav" alt="" src="${esc(`${new URL(c.url).origin}/favicon.ico`)}" data-h="${hueOf(c.site)}" referrerpolicy="no-referrer">`;
export function citeFold(cites, run, last) {
  const box = el(`<div class="ct"><button type="button" data-ui="toggle" class="ct-fold" aria-expanded="false">${cites.length} 个来源${icon("chevron")}</button><div class="ct-list" hidden>${
    cites.map((c) => `<a class="ct-item" href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${siteIcon(c)}<span>${esc(c.title || c.site)}</span><small>${esc(c.site)}</small></a>`).join("")}</div></div>`);
  box.querySelectorAll("img.ct-fav").forEach((img) => img.addEventListener("error", () => {
    img.replaceWith(Object.assign(document.createElement("i"), { className: "ct-fav ct-dot", style: `--h:${img.dataset.h}` }));
  }, { once: true }));
  if (last?.isConnected && last.classList.contains("bub")) last.append(box); else place(box, run);
  const list = box.querySelector(".ct-list");
  const fold = box.querySelector(".ct-fold");
  fold.addEventListener("click", () => {
    list.hidden = !list.hidden;
    box.classList.toggle("open", !list.hidden);
    fold.setAttribute("aria-expanded", String(!list.hidden));
  });
}
