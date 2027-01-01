// 大图的缩放和拖动（看图器单张模式）：打开时整张放得下；长图（截长屏）按宽度铺开、从顶上开始，上下滚动看。
// 原始大小 = 一个图片像素对一个屏幕像素（Retina 上是半个 CSS 像素），和看图软件的「实际像素」一样；打开时也不超过它。
// 双击在「合适大小」和「原始大小（1:1）」之间切换，以点的地方为中心；⌘ / Ctrl + 滚轮、触控板双指捏合连续缩放，以鼠标所在处为中心；
// 放大后拖动、滚轮移动画面；键盘 0 合适大小、1 原始大小、+ / - 放大缩小。缩放时底部短暂显示比例。
import { el } from "./core.js";

const MAX = 8;          // 最大放大到原始大小的几倍
const ONE = () => 1 / (devicePixelRatio || 1);  // 原始大小时的缩放：一个图片像素 = 一个屏幕像素
const STEP = 1.25;      // + / - 一次缩放多少
const LONG = 2.5;       // 高比宽大这么多算长图：按宽度铺开
const WHEEL = 0.01;     // 捏合 / ⌘ 滚轮：每单位滚动缩放的比例（指数）
const PCT_MS = 1100;    // 比例显示多久后淡掉
// 能放多大：和 .va-pic.big 原来的上限一样（左右留出翻页箭头，上下留出顶栏、说的话和底下一排小图）
const area = () => ({ W: Math.max(200, Math.min(1100, innerWidth - 152)), H: Math.max(200, innerHeight - 290) });
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

export function panZoom(frame) {
  const inner = frame.querySelector(".va-zin"), img = inner?.querySelector("img");
  if (!img) return { destroy() {}, key() { return false; } };
  const pct = el(`<span class="va-zpct" aria-hidden="true"></span>`);
  frame.append(pct);
  let w = 0, h = 0, s = 1, x = 0, y = 0, home = 1, ready = false, hide = 0, drag = null;
  const fitAll = () => { const { W, H } = area(); return Math.min(ONE(), W / w, H / h); };
  const homeScale = () => (h / w > LONG ? Math.min(ONE(), area().W / w) : fitAll());
  // 框的大小跟着画出来的图，放不下就停在可用区域：没放大时和原来一样贴着图，角标还在图的角上
  const size = () => {
    const { W, H } = area();
    frame.style.width = `${Math.min(w * s, W)}px`;
    frame.style.height = `${Math.min(h * s, H)}px`;
  };
  const place = () => {
    const bw = frame.clientWidth, bh = frame.clientHeight;
    x = clamp(x, Math.min(0, bw - w * s), 0);
    y = clamp(y, Math.min(0, bh - h * s), 0);
    inner.style.transform = `translate(${x}px, ${y}px) scale(${s})`;
    frame.classList.toggle("pan", w * s > bw + 0.5 || h * s > bh + 0.5);
  };
  const flash = () => {
    pct.textContent = `${Math.round(s / ONE() * 100)}%`;
    pct.classList.add("on");
    clearTimeout(hide);
    hide = setTimeout(() => pct.classList.remove("on"), PCT_MS);
  };
  // 缩放到 ns，屏幕上 (cx, cy) 那一点的内容保持不动（没给点就按框的中心）
  const zoomTo = (ns, cx, cy, quiet = false) => {
    ns = clamp(ns, Math.min(home, fitAll()), MAX * ONE());
    const r = frame.getBoundingClientRect();
    cx ??= r.left + r.width / 2;
    cy ??= r.top + r.height / 2;
    const ux = (cx - r.left - x) / s, uy = (cy - r.top - y) / s;
    s = ns;
    size();
    const r2 = frame.getBoundingClientRect();
    x = cx - r2.left - ux * s;
    y = cy - r2.top - uy * s;
    place();
    if (!quiet) flash();
  };
  const reset = (quiet = false) => {
    home = homeScale();
    s = home; x = 0; y = 0;
    size(); place();
    if (!quiet) flash();
  };
  const start = () => {
    w = img.naturalWidth; h = img.naturalHeight;
    if (!w || !h) return;
    img.style.width = `${w}px`;
    img.style.height = `${h}px`;
    ready = true;
    reset(true);
    frame.classList.remove("wait");
  };
  frame.classList.add("wait");
  if (img.complete && img.naturalWidth) start();
  else img.addEventListener("load", start, { once: true });
  img.addEventListener("error", () => frame.classList.remove("wait"), { once: true });

  const onWheel = (e) => {
    if (!ready) return;
    if (e.ctrlKey || e.metaKey) {  // 触控板捏合在浏览器里就是带 Ctrl 的滚轮
      e.preventDefault();
      zoomTo(s * Math.exp(-clamp(e.deltaY, -50, 50) * WHEEL), e.clientX, e.clientY);
    } else if (frame.classList.contains("pan")) {
      e.preventDefault();
      x -= e.deltaX; y -= e.deltaY;
      place();
    }
  };
  const onDouble = (e) => {
    if (!ready) return;
    e.preventDefault();
    if (Math.abs(s - home) > 0.01) reset();
    else zoomTo(home < ONE() - 1e-6 ? ONE() : home * 2, e.clientX, e.clientY);
  };
  const onDown = (e) => {
    if (!ready || e.button !== 0 || !frame.classList.contains("pan")) return;
    e.preventDefault();
    drag = { px: e.clientX, py: e.clientY, x, y };
    frame.setPointerCapture(e.pointerId);
    frame.classList.add("drag");
  };
  const onMove = (e) => {
    if (!drag) return;
    x = drag.x + e.clientX - drag.px;
    y = drag.y + e.clientY - drag.py;
    place();
  };
  const onUp = () => { drag = null; frame.classList.remove("drag"); };
  const onResize = throttle(() => { if (ready) reset(true); });
  // 窗口拖到另一块屏（像素密度变了）：原始大小跟着变，重新排一次
  let dpr = null;
  const watchDpr = () => {
    dpr = matchMedia(`(resolution: ${devicePixelRatio}dppx)`);
    dpr.addEventListener("change", onDpr, { once: true });
  };
  const onDpr = () => { onResize(); watchDpr(); };
  watchDpr();
  frame.addEventListener("wheel", onWheel, { passive: false });
  frame.addEventListener("dblclick", onDouble);
  frame.addEventListener("pointerdown", onDown);
  frame.addEventListener("pointermove", onMove);
  frame.addEventListener("pointerup", onUp);
  frame.addEventListener("pointercancel", onUp);
  addEventListener("resize", onResize);
  return {
    // 看图器的按键：用掉了回 true
    key(e) {
      if (!ready || e.metaKey || e.ctrlKey || e.altKey) return false;
      if (e.key === "0") reset();
      else if (e.key === "1") zoomTo(ONE());
      else if (e.key === "=" || e.key === "+") zoomTo(s * STEP);
      else if (e.key === "-" || e.key === "_") zoomTo(s / STEP);
      else return false;
      return true;
    },
    destroy() { clearTimeout(hide); onResize.cancel(); removeEventListener("resize", onResize); dpr?.removeEventListener("change", onDpr); },
  };
}
