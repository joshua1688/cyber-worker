// 直播画面上的截图效果：两束光绕着要截的那块跑，截下时框里闪一下白、快门响一声，缩成小图飞到右下角。周围不变暗。
// 录像里的是 automation/broadcast/shot_frame.py 画的，两边的时长、颜色、粗细对着改
import { S } from "./core.js";
import { cursorNow } from "./cursor.js";
import { canvas } from "./dom.js";
import { viewImages } from "./viewer.js";
import { calmMotion } from "./window.js";
const GREEN = [47, 201, 142], BLUE = [53, 190, 235];
const REACH = 500, PULL_STEPS = 12, START = [0.18, 0.86];  // 光标先游到左上角，到了才拉框；路线每段取几个点；还没有光标时从哪出来
const GROW = 600, SPEED = 0.42, TAIL = 0.34, HEAD = 0.1;  // 框长到位多久；一秒绕几圈；光尾、光头前面淡出那段占一圈的多少
const LINE = 3.5, BEAM = 5, GLOW = 9, SOFT = 6, RADIUS = 14;  // 1920 宽的画面上多粗；光晕缩小这么多倍再放大，就糊了
const FLASH = 300, OUT_AT = 250, OUT = 300, FLY_AT = 250, FLY = 600, SAID_AT = 800, GONE = 350;
const SHOWN = FLY_AT + FLY + 5000;  // 小图落到角上以后停 5 秒，长图短图一样
const THUMB = 0.16, THUMB_TALL = 0.3, STALE = 120000;
const LONG_TALL = 0.55, LONG_WIDE = 0.05, PIC_WAIT = 1500;  // 长图：最高、最窄占画面的多少，再长就只露出最后一截；图没到先等这么久再飞
const cl = (x) => Math.max(0, Math.min(1, x)), smooth = (v) => { const x = cl(v); return x * x * (3 - 2 * x); };
// 收到一下：frame 框住（没有 box 是没截成，收起来），shutter 截下来了
export function addShot(o) {
  const now = performance.now(), old = S.shot;
  if (!o.box) { if (o.kind === "frame") S.shot = null; return; }  // 没有框的 shutter：截的不在这个画面上，只响一声
  const begins = o.kind === "frame" && !(old && old.at == null);
  if (o.kind === "frame") {
    const same = old && old.at == null;
    S.shot = { box: o.box, t: same ? old.t : now + (calmMotion() ? 0 : REACH), seen: now, at: null, screens: o.screens || 0 };
  } else S.shot = { box: o.box, t: old?.t ?? now, seen: now, at: now, screens: old?.screens || 0, long: longPic(o.pic, now) };
  if (o.glide) S.glides = true;  // 开着「显示操作效果」：这件事第一步就截图时，还没收到过光标的路线
  if (begins) pullCursor(o.box, now);
}
// 光标游到要截的那块的左上角，再和框一起拉到右下角；快占满画面的（整个窗口）停在中间。这一步的光标不再照步骤的位置摆
function pullCursor([x0, y0, x1, y1], now) {
  const c = S.cursor, from = c ? cursorNow(now) : { x: START[0], y: START[1] }, born = c ? c.born : now;
  const whole = x1 - x0 > 0.9, to = whole ? [(x0 + x1) / 2, (y0 + y1) / 2] : [x0, y0];
  S.hand = S.stepKey;
  if (calmMotion()) { S.cursor = { x: x1, y: y1, fromX: from.x, fromY: from.y, t: now, born }; return; }
  const keys = [[from.x, from.y, 0]];
  for (let i = 1; i <= PULL_STEPS; i++) {
    const k = smooth(i / PULL_STEPS);
    keys.push([from.x + (to[0] - from.x) * k, from.y + (to[1] - from.y) * k, REACH / 1000 * i / PULL_STEPS]);
  }
  for (let i = 1; !whole && i <= PULL_STEPS; i++) {
    const k = 1 - (1 - i / PULL_STEPS) ** 3;
    keys.push([x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, (REACH + GROW * i / PULL_STEPS) / 1000]);
  }
  S.cursor = { keys, key: `shot|${now}`, t: now, born, dir: c?.dir ?? null, last: null, arrow: !S.glides };
}
// 滚着拼起来的长图：飞到角上的小图画它，框里只有最后一屏
function longPic(rel, now) {
  if (!rel) return null;
  const img = new Image();
  img.src = `/api/images/file/${rel.split("/").map(encodeURIComponent).join("/")}`;
  return { img, rel, until: now + PIC_WAIT };
}
const loaded = (g) => !!g.long && g.long.img.complete && g.long.img.naturalWidth > 0;
// 长图飞到一半（f 0–1）画在哪、露出它最下面的多少行：起飞时和框里的最后一屏一样，边飞边往上展开
function flying(bx, by, bw, bh, img, f, area, gap, foot) {
  const iw = img.naturalWidth, ih = img.naturalHeight;
  const w = Math.max(Math.min(bw, THUMB * area.w, LONG_TALL * area.h * iw / ih), Math.min(bw, LONG_WIDE * area.w));
  const h = Math.min(LONG_TALL * area.h, w * ih / iw), tw = bw + (w - bw) * f, rows = Math.min(ih, (bh + (h - bh) * f) * iw / tw);
  const th = rows * tw / iw;
  return { tw, th, rows, tx: bx + (area.x + area.w - gap - tw - bx) * f, ty: by + (area.y + area.h - gap - foot - th - by) * f };
}
export function shotAlive(now) {
  const g = S.shot;
  if (g && (g.at != null ? now - g.at > SHOWN + GONE : now - g.seen > STALE)) S.shot = null;
  return !!S.shot;
}
// 圆角框上从左上角起顺时针走 d 长的那一点：按周长走，长边短边上一样快
function around(x, y, w, h, r, d) {
  const q = Math.PI * r / 2, a = w - 2 * r, b = h - 2 * r;
  const corner = (cx, cy, turn, s) => [cx + r * Math.cos(turn + s / r), cy + r * Math.sin(turn + s / r)];
  const legs = [[a, (s) => [x + r + s, y]], [q, (s) => corner(x + w - r, y + r, -Math.PI / 2, s)],
    [b, (s) => [x + w, y + r + s]], [q, (s) => corner(x + w - r, y + h - r, 0, s)],
    [a, (s) => [x + w - r - s, y + h]], [q, (s) => corner(x + r, y + h - r, Math.PI / 2, s)],
    [b, (s) => [x, y + h - r - s]], [q, (s) => corner(x + r, y + r, Math.PI, s)]];
  for (const [n, at] of legs) { if (d <= n) return at(d); d -= n; }
  return [x + r, y];
}
const soft = document.createElement("canvas");
function border(ctx, x, y, w, h, t, alpha, u) {
  if (w < 8 * u || h < 8 * u) return;
  const r = Math.min(RADIUS * u, w / 2, h / 2), total = 2 * (w + h - 4 * r) + 2 * Math.PI * r, n = Math.max(60, Math.round(total / Math.max(3, 7 * u)));
  const pts = Array.from({ length: n + 1 }, (_, i) => around(x, y, w, h, r, i / n * total));
  const m = (LINE + BEAM + GLOW) * 2 * u, z = 1 / Math.max(1, SOFT * u);
  soft.width = Math.ceil((w + 2 * m) * z); soft.height = Math.ceil((h + 2 * m) * z);
  const g = soft.getContext("2d");
  g.setTransform(z, 0, 0, z, (m - x) * z, (m - y) * z);
  const seg = (c, i, width, color, a) => {
    const [p, q] = [pts[i], pts[i + 1]];
    c.beginPath(); c.moveTo(...p); c.lineTo(q[0] + (q[0] - p[0]) * 0.06, q[1] + (q[1] - p[1]) * 0.06);
    c.lineWidth = width * u; c.strokeStyle = `rgba(${color.map(Math.round)},${a})`; c.stroke();
  };
  const lit = [];
  for (let i = 0; i < n; i++) {  // 每一点有多亮、归哪束光
    let v = ((t * SPEED - i / n) % 1 + 1) % 1 * 2, which = Math.floor(v) % 2;
    v %= 1;
    if (v > 1 - HEAD) which = 1 - which;
    const b = Math.max(cl(1 - v / TAIL) ** 1.6, smooth((v - (1 - HEAD)) / HEAD));
    if (b > 0.01) lit.push([i, b, which ? BLUE : GREEN]);
  }
  for (const [i, b, c] of lit) seg(g, i, LINE + BEAM * b + GLOW, c, 0.75 * b);
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.drawImage(soft, x - m, y - m, soft.width / z, soft.height / z);
  for (const [width, color] of [[LINE + 5, "rgba(10,20,18,.1)"], [LINE, `rgba(${GREEN},.55)`]]) {
    ctx.lineWidth = width * u; ctx.strokeStyle = color;
    ctx.beginPath(); ctx.roundRect(x, y, w, h, r); ctx.stroke();
  }
  for (const [i, b, c] of lit) seg(ctx, i, LINE + BEAM * b, c.map((k) => k * (1 - 0.13 * b * b)), b);
  ctx.restore();
}
// area：画面在画布上的位置 {x, y, w, h}；pill 画一个标签
export function drawShot(ctx, area, u, now, img, pill) {
  if (!shotAlive(now)) return;
  const g = S.shot;
  if (g.at != null && g.long && !loaded(g) && now < g.long.until && now - g.at > FLY_AT) g.at = now - FLY_AT;  // 图还没到：框先留着
  const done = g.at == null ? null : now - g.at, t = now - g.t;
  const bx = area.x + g.box[0] * area.w, by = area.y + g.box[1] * area.h, bw = (g.box[2] - g.box[0]) * area.w, bh = (g.box[3] - g.box[1]) * area.h;
  if (done != null && !g.thumb) {  // 截下那一刻的画面：之后画面变了，小图不跟着变
    g.thumb = document.createElement("canvas");
    g.thumb.width = Math.max(1, Math.round(bw)); g.thumb.height = Math.max(1, Math.round(bh));
    g.thumb.getContext("2d").drawImage(img, g.box[0] * img.width, g.box[1] * img.height, (g.box[2] - g.box[0]) * img.width, (g.box[3] - g.box[1]) * img.height, 0, 0, g.thumb.width, g.thumb.height);
  }
  if (done != null && done < FLASH) {
    ctx.save(); ctx.globalAlpha = 0.6 * (1 - done / FLASH); ctx.fillStyle = "#fff"; ctx.fillRect(bx, by, bw, bh); ctx.restore();
  }
  // 边框的外沿正好是截图的边：框住多少就截下多少，外面的东西（滚动条）一点不压，光晕也不溢出去
  const half = LINE * u / 2, x0 = bx + half, y0 = by + half, w = bw - LINE * u, h = bh - LINE * u;
  const a = cl(t / 150) * (done == null ? 1 : 1 - cl((done - OUT_AT) / OUT)), calm = calmMotion();
  if (a > 0) {
    ctx.save(); ctx.beginPath(); ctx.rect(bx, by, bw, bh); ctx.clip();
    let k = calm ? 1 : 1 - (1 - cl(t / GROW)) ** 3;
    if (w > area.w * 0.9) { k = 0.92 + 0.08 * k; border(ctx, x0 + w * (1 - k) / 2, y0 + h * (1 - k) / 2, w * k, h * k, calm ? 0 : t / 1000, a, u); }
    else border(ctx, x0, y0, w * k, h * k, calm ? 0 : t / 1000, a, u);
    ctx.restore();
    if (g.screens) pill(`已截 ${g.screens.toFixed(1)} 屏`, x0 + w / 2, y0 + h - 30 * u, a);
  }
  if (done == null || done < FLY_AT) return;
  const f = calm ? 1 : smooth((done - FLY_AT) / FLY), k = 1 + (Math.min(1, THUMB * area.w / bw, THUMB_TALL * area.h / bh) - 1) * f, fade = 1 - cl((done - SHOWN) / GONE);
  const gap = 24 * u, foot = 40 * u, long = loaded(g) ? flying(bx, by, bw, bh, g.long.img, f, area, gap, foot) : null;
  const tw = long ? long.tw : bw * k, th = long ? long.th : bh * k;
  const tx = long ? long.tx : bx + (area.x + area.w - gap - tw - bx) * f, ty = long ? long.ty : by + (area.y + area.h - gap - foot - th - by) * f;
  ctx.save(); ctx.globalAlpha = fade;
  if (long) {
    const pic = g.long.img;
    ctx.drawImage(pic, 0, pic.naturalHeight - long.rows, pic.naturalWidth, long.rows, tx, ty, tw, th);
  } else ctx.drawImage(g.thumb, tx, ty, tw, th);
  ctx.strokeStyle = "#fff"; ctx.lineWidth = 3 * u; ctx.strokeRect(tx, ty, tw, th);
  ctx.restore();
  g.at_rest = f === 1 && long ? { x: tx, y: ty, w: tw, h: th } : null;
  pill("截好了", area.x + area.w - gap - tw / 2, area.y + area.h - gap - 14 * u, cl((done - SAID_AT) / 200) * fade);
}
// 落在角上的长图点一下打开看整张；别的地方照画面原来的点法
const restAt = (e) => {
  const r = S.shot?.at_rest, b = canvas.getBoundingClientRect();
  if (!r || !b.width) return false;
  const x = (e.clientX - b.left) * canvas.width / b.width, y = (e.clientY - b.top) * canvas.height / b.height;
  return x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h;
};
canvas.addEventListener("click", (e) => {
  if (!restAt(e)) return;
  e.stopImmediatePropagation();
  viewImages({ title: "长图", pics: [{ store: "captures", image: S.shot.long.rel }] }, "one", 0);
}, true);
canvas.addEventListener("pointermove", (e) => canvas.classList.toggle("on-shot", restAt(e)));
