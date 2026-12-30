// 手机看图的手势：双指缩放、双击放大 / 还原、放大后拖着看（松手带惯性）、左右滑翻页、往下拖关掉、点一下收放按钮。
// 一张图的大小和位置是 {s, x, y}：s 是相对「整张放得下」的倍数，x / y 是离正中多远（CSS 像素）
const TAP_SLOP = 8;       // 手指动了这么多才算拖
const DOUBLE_MS = 260;    // 两下之间最多隔多久算双击
const MAX = 6;            // 双指最多放大到几倍
const DOUBLE_MIN = 2.2;   // 双击至少放大到几倍；铺满屏幕要更大就铺满
const RUBBER = .35;       // 拖过边界、缩过头时跟手的比例
const PAGE_SHARE = .28;   // 滑过屏宽的这么多就翻页
const PAGE_SPEED = .4;    // 或者滑得够快（像素 / 毫秒）
const DROP = 110;         // 往下拖这么多就关掉
const DECAY = .995;       // 惯性每毫秒剩多少
const LONG = 2.4;         // 比整屏放得下时的宽度差这么多倍算长图：按宽度铺开、从顶上看
const BLUR_MAX = 4;       // 很小的图最多放大到原来几倍，再大就糊了
export const GAP = 16;    // 两张图之间的缝

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const rubber = (v, lo, hi) => (v < lo ? lo + (v - lo) * RUBBER : v > hi ? hi + (v - hi) * RUBBER : v);

/** 一张图怎么摆：自然大小 nw×nh 放进 W×H。home = 打开时的倍数和位置（长图铺满宽度、从顶上开始）。 */
export function layout(nw, nh, W, H) {
  const fit = Math.min(W / nw, H / nh, BLUR_MAX), w = nw * fit, h = nh * fit;
  const long = h >= H - 1 && W / w > LONG;
  const s = long ? W / w : 1;
  return { w, h, home: { s, x: 0, y: long ? (h * s - H) / 2 : 0 }, double: Math.max(DOUBLE_MIN, W / w, H / h) };
}
/** 能拖到哪：图比屏幕大多少就能拖多少，没超过就停在正中。 */
export const limits = (b, s, W, H) => ({ x: Math.max(0, (b.w * s - W) / 2), y: Math.max(0, (b.h * s - H) / 2) });

/**
 * stage：接手势的整块。hooks：slide(d) 第 d 张（-1 / 0 / 1）的 {img, nw, nh} 或 null，
 * track(px, ms) 把三张一起横着挪，turn(d) 翻过去了，drop(dy, done) 往下拖（done = 关掉），tap() 点了一下，zoomed(on)
 */
export function gestures(stage, hooks) {
  const W = () => stage.clientWidth, H = () => stage.clientHeight;
  const fingers = new Map();
  let box = null, at = { s: 1, x: 0, y: 0 }, from = null, mode = "", samples = [];
  let raf = 0, lastTap = null, tapTimer = 0, turning = false;

  const draw = (ms = 0) => {
    const one = hooks.slide(0);
    if (!one) return;
    one.img.style.transition = ms ? `transform ${ms}ms cubic-bezier(.2, .8, .2, 1)` : "none";
    one.img.style.transform = `translate(-50%, -50%) translate(${at.x}px, ${at.y}px) scale(${at.s})`;
    hooks.zoomed(at.s > box.home.s + .01);
  };
  const settle = (ms = 220) => {  // 收回到能停的位置
    at.s = clamp(at.s, Math.min(1, box.home.s), Math.max(MAX, box.double));
    if (at.s < box.home.s) at = { ...box.home };
    const m = limits(box, at.s, W(), H());
    at.x = clamp(at.x, -m.x, m.x);
    at.y = clamp(at.y, -m.y, m.y);
    draw(ms);
  };
  const put = (one) => {  // 摆好一张（还没加载出来就等它）
    const b = one?.nw ? layout(one.nw, one.nh, W(), H()) : null;
    if (!b) return null;
    Object.assign(one.img.style, { width: `${b.w}px`, height: `${b.h}px`, transition: "none",
      transform: `translate(-50%, -50%) translate(0px, ${b.home.y}px) scale(${b.home.s})` });
    return b;
  };
  const reset = () => {
    cancelAnimationFrame(raf);
    mode = ""; from = null;
    put(hooks.slide(-1)); put(hooks.slide(1));
    box = put(hooks.slide(0));
    at = box ? { ...box.home } : { s: 1, x: 0, y: 0 };
    hooks.zoomed(false);
  };
  const around = (cx, cy, s) => {  // 缩到 s，手指下的那一点不动
    const px = cx - W() / 2, py = cy - H() / 2, k = s / at.s;
    at = { s, x: px - (px - at.x) * k, y: py - (py - at.y) * k };
  };
  const toggle = (cx, cy) => {
    if (!box) return;
    if (at.s > box.home.s + .01) at = { ...box.home };
    else around(cx, cy, box.home.s > 1 ? box.home.s * 2 : box.double);
    settle(260);
  };
  const begin = () => {
    const p = [...fingers.values()];
    from = { at: { ...at }, p: p.map((q) => ({ ...q })) };
    samples = [];
    if (p.length === 2) {
      from.d = Math.max(1, Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y));
      from.c = { x: (p[0].x + p[1].x) / 2, y: (p[0].y + p[1].y) / 2 };
    }
  };
  const speed = () => {
    const a = samples[0], b = samples[samples.length - 1];
    return a && b.t > a.t ? { x: (b.x - a.x) / (b.t - a.t), y: (b.y - a.y) / (b.t - a.t) } : { x: 0, y: 0 };
  };
  const fling = (v) => {
    let t = performance.now();
    const step = (now) => {
      const dt = Math.min(40, now - t), m = limits(box, at.s, W(), H());
      t = now;
      at.x += v.x * dt; at.y += v.y * dt;
      v = { x: v.x * DECAY ** dt, y: v.y * DECAY ** dt };
      if (Math.abs(at.x) > m.x) { at.x = clamp(at.x, -m.x, m.x); v.x = 0; }
      if (Math.abs(at.y) > m.y) { at.y = clamp(at.y, -m.y, m.y); v.y = 0; }
      draw();
      if (Math.hypot(v.x, v.y) > .02) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  };
  const turn = (d) => {
    turning = true;
    hooks.track(-d * (W() + GAP), 240);
    setTimeout(() => { turning = false; hooks.turn(d); }, 240);
  };

  const down = (e) => {
    if (turning || (e.pointerType === "mouse" && e.button)) return;
    cancelAnimationFrame(raf);
    stage.setPointerCapture?.(e.pointerId);
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (fingers.size === 1) { mode = "press"; begin(); }
    else if (fingers.size === 2) {
      if (mode === "page") hooks.track(0, 160);
      if (mode === "drop") hooks.drop(0, false);
      mode = box ? "pinch" : "";
      begin();
    }
  };
  const move = (e) => {
    const p = fingers.get(e.pointerId);
    if (!p || !from) return;
    p.x = e.clientX; p.y = e.clientY;
    if (mode === "pinch") {
      const q = [...fingers.values()];
      const d = Math.hypot(q[0].x - q[1].x, q[0].y - q[1].y), c = { x: (q[0].x + q[1].x) / 2, y: (q[0].y + q[1].y) / 2 };
      at = { ...from.at };
      around(from.c.x, from.c.y, rubber(from.at.s * d / from.d, box.home.s, Math.max(MAX, box.double)));
      at.x += c.x - from.c.x; at.y += c.y - from.c.y;
      return draw();
    }
    const dx = p.x - from.p[0].x, dy = p.y - from.p[0].y;
    samples.push({ t: e.timeStamp, x: p.x, y: p.y });
    while (samples.length > 2 && e.timeStamp - samples[0].t > 90) samples.shift();
    if (mode === "press" && Math.hypot(dx, dy) > TAP_SLOP) {
      const m = box ? limits(box, at.s, W(), H()) : { x: 0, y: 0 }, across = Math.abs(dx) > Math.abs(dy);
      // 图还能往这边拖就拖图；已经到边了：横着翻页，往下关掉
      const canX = across && m.x > 0 && Math.abs(at.x + Math.sign(dx)) <= m.x;
      const canY = !across && m.y > 0 && Math.abs(at.y + Math.sign(dy)) <= m.y;
      mode = canX || canY || (box && at.s > box.home.s + .01 && !across) ? "pan" : across ? "page" : dy > 0 ? "drop" : "none";
    }
    if (mode === "pan") {
      const m = limits(box, at.s, W(), H());
      at.x = rubber(from.at.x + dx, -m.x, m.x);
      at.y = rubber(from.at.y + dy, -m.y, m.y);
      draw();
    } else if (mode === "page") {
      hooks.track(hooks.slide(dx < 0 ? 1 : -1) ? dx : dx * RUBBER, 0);
    } else if (mode === "drop") hooks.drop(Math.max(0, dy), false);
  };
  const up = (e) => {
    const p = fingers.get(e.pointerId);
    if (!p) return;
    fingers.delete(e.pointerId);
    if (mode === "pinch") {  // 抬起一根：剩下那根接着拖
      if (fingers.size) { mode = "pan"; begin(); } else settle();
      return;
    }
    if (fingers.size || !from) return;
    const dx = p.x - from.p[0].x, dy = p.y - from.p[0].y, v = speed(), gone = e.type === "pointercancel";
    const was = mode;
    mode = "";
    if (was === "pan") {
      const m = limits(box, at.s, W(), H());
      if (!gone && Math.abs(at.x) <= m.x && Math.abs(at.y) <= m.y && Math.hypot(v.x, v.y) > .15) fling(v); else settle();
    } else if (was === "page") {
      const d = dx < 0 ? 1 : -1, far = Math.abs(dx) > W() * PAGE_SHARE || (Math.abs(v.x) > PAGE_SPEED && v.x * dx > 0);
      if (!gone && far && hooks.slide(d)) turn(d); else hooks.track(0, 200);
    } else if (was === "drop") {
      hooks.drop(Math.max(0, dy), !gone && (dy > DROP || v.y > .8));
    } else if (was === "press" && !gone) {
      clearTimeout(tapTimer);
      if (lastTap && e.timeStamp - lastTap.t < DOUBLE_MS && Math.hypot(p.x - lastTap.x, p.y - lastTap.y) < 40) {
        lastTap = null;
        return toggle(p.x, p.y);
      }
      lastTap = { t: e.timeStamp, x: p.x, y: p.y };
      tapTimer = setTimeout(hooks.tap, DOUBLE_MS);
    }
  };
  stage.addEventListener("pointerdown", down);
  stage.addEventListener("pointermove", move);
  stage.addEventListener("pointerup", up);
  stage.addEventListener("pointercancel", up);
  addEventListener("resize", reset);
  return { reset, stop() { cancelAnimationFrame(raf); clearTimeout(tapTimer); removeEventListener("resize", reset); } };
}
