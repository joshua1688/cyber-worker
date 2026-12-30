// 表情包：先占位、图来了放进去，点开看大图
import { modelAsk, note } from "./bubbles.js";
import { place } from "./chain.js";
import { el, esc, S } from "./core.js";
import { body } from "./dom.js";
// 回答配的表情包：图在后台换字。字先发，打完最多再等 STICKER_WAIT；等不到、你又说话了，这次就不发也不补。
// 只发一张表情包（没有字）却没做出来：把图上那句当成字发
export const STICKER_WAIT = 3000;
export const STICKER_MARK = "[表情包]";  // 和 engine/humanize.STICKER_MARK 一样
export function stickerAfter(s, run, typed, alone = false) {
  if (s?.ask && !S.restoring) { Promise.resolve(typed).then(() => place(modelAsk(s.ask), run)); return; }
  if (!s?.src) return;
  if (S.restoring) { sticker(s.src, run, s.alt); return; }
  const asked = performance.now();
  const got = fetch(s.src).then((r) => (r.ok ? r.blob() : null)).catch(() => null);  // 字还在打时就开始取
  const late = new Promise((r) => setTimeout(() => r(null), STICKER_WAIT));
  // 先等字全部打完，再看图：好了马上发，没好最多再等 STICKER_WAIT（图先到也不插到字中间）
  Promise.resolve(typed).then(() => Promise.race([got, late])).then((blob) => {
    if ((S.spokeAt || 0) > asked) return;
    if (blob) sticker(URL.createObjectURL(blob), run, s.alt, s.src);
    else if (alone && s.alt) note(s.alt, "", run);
  });
}
// 表情包：单独一条，不套气泡；点开看大图：手机用手机的看图页，电脑整页黑底，Esc / ✕ 关。from：图在电脑上的地址（src 可能是取好的本地副本）
export function stickerEl(src, alt = "", runId = "", from = src) {
  const n = el(`<button type="button" class="assist-sticker" data-ui="view" aria-label="表情包${alt ? `「${esc(alt)}」` : ""}，点开看大图"><img alt="" src="${esc(src)}"></button>`);
  if (runId) n.dataset.run = runId;
  n.querySelector("img").addEventListener("error", () => n.remove(), { once: true });  // 程序重启过，做好的图不在了
  n.querySelector("img").addEventListener("load", () => { if (body.scrollHeight - body.scrollTop - body.clientHeight < 200) body.scrollTop = body.scrollHeight; }, { once: true });
  n.addEventListener("click", () => viewSticker(src, n, from));
  return n;
}
export function sticker(src, run = null, alt = "", from = src) {
  body.querySelector(".assist-empty")?.remove();
  const n = stickerEl(src, alt, "", from);
  const keep = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  place(n, run);
  const bottom = () => { if (keep) body.scrollTop = body.scrollHeight; };
  bottom();
  n.querySelector("img").addEventListener("load", bottom, { once: true });  // 图出来才知道多高
  return n;
}
function viewSticker(src, opener, from) {
  if (S.viewHere) {
    const pic = { url: src, saveAs: { url: from, id: from.split("/").pop().slice(0, 8), ext: "png" } };
    fetch(src).then((r) => r.blob()).then((b) => { pic.saveAs.ext = b.type.split("/")[1] || "png"; }).catch(() => {});  // 动图存下来还是动图
    return S.viewHere({ title: "表情包", pics: [pic] }, "one", 0);
  }
  const box = el(`<div class="stk-view" role="dialog" aria-modal="true" aria-label="表情包"><img alt="" src="${esc(src)}"><button type="button" class="icon-btn" data-ui="close" data-close aria-label="关闭">${icon("x")}</button></div>`);
  document.body.append(box);
  const img = box.querySelector("img");  // 小图最多放大到 2 倍，再大就糊了
  const fit = () => { img.style.width = `${img.naturalWidth * 2}px`; };
  if (img.complete) fit(); else img.addEventListener("load", fit, { once: true });
  const close = () => { removeEventListener("keydown", onKey, true); box.remove(); opener?.focus(); };
  const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
  addEventListener("keydown", onKey, true);
  box.querySelector("[data-close]").addEventListener("click", close);
  box.querySelector("[data-close]").focus();
}
// 全屏时从头像冒的回话：和聊天框里一样分成几条（一条一个气泡，接着说），[表情包] 那个位置放图，没写位置的图放最后
export const STICKER_SLOT = "[表情包]";  // 和 engine/humanize.STICKER_MARK 一样
