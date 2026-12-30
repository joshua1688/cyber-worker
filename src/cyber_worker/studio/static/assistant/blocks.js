// show 积木卡片（kind=blocks）：模型搭的积木照着画。图都在卡片的 pics 里，积木里只写序号（pic）；
// 点任何一张图打开同一个图片查看器，前后翻得到这张卡片里所有的图。怎么排由模型挑，这里只管画得下：
// 窗口窄了少几列（容器查询），图多了先放 max 张、最后一格写 +N。
import { note } from "./bubbles.js";
import { start } from "./composer.js";
import { esc } from "./core.js";
import { head } from "./dom.js";
import { tag } from "./effects.js";
import { inline, shownUrl, TONE_WORD } from "./markdown.js";
import { briefUrl, clockOf, LOADED } from "./video-cards.js";

export const imageUrl = (p) => p.url ? p.url : p.store === "captures"
  ? `/api/images/file/${p.image.split("/").map(encodeURIComponent).join("/")}` : briefUrl(p.image);
const SOURCE_TAG = { capture: "截图", web: "原图" };  // 本机图片不标：那是你自己的图
// 图上右下角的小标签：模型写的 tag 优先；视频镜头写开始时间
export const picTag = (p, ref = {}) => ref.tag || (p.store === "videos" ? clockOf(p.start || 0) : "");
export const sourceTag = (p) => p.store === "videos" ? clockOf(p.start || 0) : p.long ? "长截图" : SOURCE_TAG[p.source] || "";

const CALL_ICON = { note: "info", tip: "spark", important: "alert", warning: "alert", caution: "alert" };
const LIMITS = { grid: 6, masonry: 3 };  // 列数上限：再多一格太小看不清

// 默认怎么排：1 张单独放、2 / 4 张两列、其余三列（朋友圈的排法）；模型写了 cols / ratio 就照它的
function gridOf(b, n) {
  const cols = Math.min(LIMITS.grid, b.cols || (n === 1 ? 1 : n === 2 || n === 4 ? 2 : 3));
  const ratio = b.ratio || (n === 1 ? "auto" : "1");
  return { cols, ratio };
}

// 单独一张图画多大：小图照原样；横图最宽占满气泡；竖图、长图高一点，再长就从顶上露出一截，点开看全
const ONE = { wide: 340, side: 220, tall: 320, min: 44 };
function oneSize(p) {
  if (!p?.w || !p.h) return "";
  const high = p.h > p.w ? ONE.tall : ONE.side;
  const w = Math.max(ONE.min, p.w * Math.min(1, ONE.wide / p.w, high / p.h), Math.min(p.w, p.h > p.w ? ONE.side : 0));
  return `--pw:${Math.round(w)}px;--ph:${high}px;`;
}
const single = (b) => b.type === "images" && !["hero", "masonry", "carousel", "compare"].includes(b.layout) && b.images?.length === 1 && (!b.ratio || b.ratio === "auto");
// 卡片里只有单张的图：气泡跟着图的大小走，不撑满一行
export const hugs = (c) => !!c.blocks?.length && c.blocks.every(single);

export function blocksHtml(c) {
  const pics = c.pics || [];
  const pic = (ref, cls = "", more = 0) => {
    const p = pics[ref.pic];
    if (!p) return "";
    const tag = picTag(p, ref);
    return `<button type="button" class="ui-p load ${cls} ${ref.mark ? "ui-hl" : ""}" data-ui="view" data-pic="${ref.pic}">`
      + `<img ${LOADED} ${p.w && p.h ? `width="${p.w}" height="${p.h}"` : ""} src="${imageUrl(p)}" alt="${esc(ref.caption || "")}" loading="lazy">`
      + (tag && !more ? `<span class="ui-tag">${esc(tag)}</span>` : "")
      + (more ? `<span class="ui-more">+${more}</span>` : "") + "</button>";
  };
  const images = (b) => {
    const all = b.images || [];
    const max = b.max && b.max < all.length ? b.max : all.length;
    const shown = all.slice(0, max), rest = all.length - max;
    const cells = (cls = "") => shown.map((r, k) => pic(r, cls, k === shown.length - 1 ? rest : 0)).join("");
    const title = b.title ? `<div class="ui-cap-h">${esc(b.title)}</div>` : "";
    if (b.layout === "hero") return `${title}<div class="ui-hero">${cells()}</div>`;
    if (b.layout === "masonry") return `${title}<div class="ui-mason" style="--cols:${Math.min(LIMITS.masonry, b.cols || 2)}">${cells()}</div>`;
    if (b.layout === "carousel") return `${title}<div class="ui-car">${cells()}</div>`;
    if (b.layout === "compare") {
      return `${title}<div class="ui-cmp" style="--cols:${shown.length}">${shown.map((r) => `<div>${pic(r)}${
        r.caption ? `<div class="ui-cap">${esc(r.caption)}</div>` : ""}</div>`).join("")}</div>`;
    }
    const g = gridOf(b, shown.length);
    const one = shown.length === 1 && g.ratio === "auto";
    const size = one ? oneSize(pics[shown[0].pic]) : "";
    return `${title}<div class="ui-g ${one ? "one" : ""}" style="${size}--cols:${g.cols};--ar:${g.ratio === "auto" ? "auto" : g.ratio}">${cells()}</div>`
      + (one && shown[0].caption ? `<div class="ui-cap left" style="${size}">${esc(shown[0].caption)}</div>` : "");
  };
  const cell = (x) => typeof x === "object" && x ? pic(x) : inline(x ?? "");
  // 一条清单：下面再分的点（items）画成里面一层，跟这一条的字左边对齐（业界的嵌套列表缩进）
  const listOf = (l, cls = "") => {
    const start = l.ordered && l.start > 1 ? ` style="counter-reset: n ${l.start - 1}"` : "";
    const lis = l.items.map(item).join("");
    return l.ordered ? `<ol class="ui-list num${cls}"${start}>${lis}</ol>` : `<ul class="ui-list${cls}">${lis}</ul>`;
  };
  const item = (x) => typeof x === "string" ? `<li><div>${inline(x)}</div></li>`
    : `<li><div>${x.title ? `<div class="ui-li-t">${inline(x.title)}</div>` : ""}${x.text ? `<div>${inline(x.text)}</div>` : ""}${
      x.quote ? `<blockquote class="ui-li-q">${inline(x.quote)}</blockquote>` : ""}${
      x.items?.length ? listOf(x, " sub") : ""}</div></li>`;
  // 一串积木：楼中楼（reply）收进紧跟着的一组，缩进挂在上面那条下面
  const runOf = (list) => {
    let out = "", reps = "";
    const flush = () => { if (reps) out += `<div class="ui-replies">${reps}</div>`; reps = ""; };
    for (const b of list || []) {
      if (b.type === "message" && b.reply && out) reps += block(b);
      else { flush(); out += block(b); }
    }
    flush();
    return out;
  };
  const block = (b) => {
    switch (b.type) {
      case "section":
        return `<div class="ui-sec">${b.title || b.note ? `<div class="ui-sec-h"><b>${esc(b.title || "")}</b>${
          b.note ? `<small>${esc(b.note)}</small>` : ""}</div>` : ""}${runOf(b.blocks)}</div>`;
      case "columns":
        return `<div class="ui-row" style="--n:${(b.blocks || []).length}">${(b.blocks || []).map((k) => `<div>${block(k)}</div>`).join("")}</div>`;
      case "heading": return `<div class="ui-h">${inline(b.text)}</div>`;
      case "text": return `<p class="ui-text">${inline(b.text)}</p>`;
      case "list": return listOf(b);
      case "callout":
        return `<div class="ui-call ${esc(b.tone || "note")}">${icon(CALL_ICON[b.tone] || "info")}<div>`
          + `<b>${esc(b.title || TONE_WORD[b.tone] || "说明")}</b>${inline(b.text)}</div></div>`;
      case "code":
        return `<div class="ui-code"><div class="ui-code-h"><span>${esc(b.lang || "代码")}</span>`
          + `<button type="button" class="ui-copy" data-ui="copy" title="复制">${icon("copy")}<span>复制</span></button></div>`
          + `<pre>${esc(b.text)}</pre></div>`;
      case "quote": return `<blockquote class="ui-quote-b">${b.who ? `<b>${esc(b.who)}</b>` : ""}${inline(b.text)}</blockquote>`;
      case "kv": return `<dl class="ui-kv">${b.pairs.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
      case "images": return images(b);
      case "message": {
        // 头像：网页给了地址就放真头像（取不到时露出底下的字）；楼中楼小一号，挂在那条下面（runOf）
        const face = b.avatar ? `<img src="${esc(b.avatar)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : "";
        const meta = [b.time && `<span>${esc(b.time)}</span>`, b.likes && `<span>👍 <b>${esc(b.likes)}</b></span>`,
          b.replies && `<span>💬 <b>${esc(b.replies)}</b></span>`, b.note && `<span>${esc(b.note)}</span>`].filter(Boolean).join("");
        return `<div class="ui-msg"><span class="ui-av" style="--h:${hueOf(b.who)}">${esc([...b.who][0] || "?")}${face}</span><div>`
          + `<div class="ui-name">${esc(b.who)}</div>${b.quote ? `<div class="ui-quote">${esc(b.quote)}</div>` : ""}`
          + `${b.text || b.to ? `<div class="ui-txt">${b.to ? `<span class="ui-to">回复 @${esc(b.to)}</span>` : ""}${esc(b.text || "")}</div>` : ""}`
          + `${b.images?.length ? images({ images: b.images, layout: "grid" }) : ""}${meta ? `<div class="ui-time">${meta}</div>` : ""}</div></div>`;
      }
      case "table": {
        const best = new Set((b.best || []).map(([r, k]) => `${r},${k}`));
        const head = b.columns?.length ? `<tr>${b.columns.map((x) => `<th>${cell(x)}</th>`).join("")}</tr>` : "";
        return `<div class="ui-tw"><table class="ui-t ${b.plain ? "plain" : ""}">${head}${b.rows.map((row, r) => `<tr>${row.map((x, k) =>
          `<td class="${best.has(`${r},${k}`) ? "best" : ""}">${cell(x)}</td>`).join("")}</tr>`).join("")}</table></div>`;
      }
      case "timeline":
        return `<div class="ui-tl">${b.steps.map((s) => `<div class="ui-st"><span class="tm">${esc(s.time || "")}</span><span class="dot"></span>`
          + `<div>${s.title ? `<b>${esc(s.title)}</b>` : ""}${s.text ? `<p>${esc(s.text)}</p>` : ""}${s.image ? pic(s.image) : ""}</div></div>`).join("")}</div>`;
      case "stat":
        return `<div class="ui-stat">${b.title ? `<div class="ui-sub">${esc(b.title)}</div>` : ""}<div class="ui-big">${esc(b.value)}${
          b.delta ? `<span class="ui-delta">${esc(b.delta)}</span>` : ""}</div>${b.note ? `<div class="ui-sub">${esc(b.note)}</div>` : ""}</div>`;
      case "bars": {
        const top = Math.max(...b.bars.map((x) => x.value), 0) || 1;
        return `${b.title ? `<div class="ui-cap-h">${esc(b.title)}</div>` : ""}<div class="ui-bars">${b.bars.map((x) =>
          `<div class="ui-bar"><span>${esc(x.label)}</span><i style="width:${Math.max(1, x.value / top * 100).toFixed(1)}%"></i>`
          + `<span>${esc(x.text ?? String(x.value))}</span></div>`).join("")}</div>`;
      }
      case "link":
        return `<a class="ui-link" href="${esc(b.url)}" title="${esc(b.url)}" target="_blank" rel="noopener noreferrer"><b>${esc(b.title || shownUrl(b.url))}</b>`
          + `${b.text ? `<span>${esc(b.text)}</span>` : ""}<small>${esc(shownUrl(b.url))}</small></a>`;
      default: return "";
    }
  };
  return `<div class="ui-blocks">${runOf(c.blocks)}</div>`;
}

// 代码块的「复制」：复制里面的字，按钮上说一声
document.addEventListener("click", (e) => {
  const b = e.target.closest?.(".ui-copy");
  if (!b) return;
  e.stopPropagation();
  navigator.clipboard?.writeText(b.closest(".ui-code").querySelector("pre").textContent).then(() => {
    b.classList.add("done");
    setTimeout(() => b.classList.remove("done"), 1500);
  }, () => {});
});

// 查看器里每张图带上它在卡片里的那句说明（同一张图出现几次：用第一句）
export function viewerPics(c) {
  const caps = {};
  const walk = (x) => {
    if (Array.isArray(x)) return x.forEach(walk);
    if (!x || typeof x !== "object") return;
    if (typeof x.pic === "number" && x.caption && !(x.pic in caps)) caps[x.pic] = x.caption;
    Object.values(x).forEach(walk);
  };
  walk(c.blocks);
  return (c.pics || []).map((p, k) => ({ ...p, caption: caps[k] || "" }));
}
