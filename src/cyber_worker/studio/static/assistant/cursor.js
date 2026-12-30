// 直播画面上的光标：像小鱼一样游到要点的地方
import { el, S } from "./core.js";
import { aimAt, IDLE_ALPHA, IDLE_RADIUS } from "./touch-points.js";
// 系统的箭头光标（28×40 点，点击点在图片里的比例）
export const CURSOR = { img: null, w: 28, h: 40, hx: 5 / 28, hy: 5 / 40 };
fetch("/api/assistant/cursor").then(async (r) => {
  if (!r.ok) return;
  const [hx, hy] = (r.headers.get("X-Hotspot") || "").split(",").map(Number);
  if (hx >= 0 && hy >= 0) { CURSOR.hx = hx; CURSOR.hy = hy; }
  CURSOR.img = await createImageBitmap(await r.blob());
}).catch(() => { /* 取不到就画一个 */ });
// 「显示操作效果」关着：系统箭头直接滑过去（先慢后快再慢，带一点弧度）
export const CURSOR_MS = 220;
export const ease = (p) => (p < 0.5 ? 4 * p * p * p : 1 - (-2 * p + 2) ** 3 / 2);
export function moveCursor(x, y) {
  const c = S.cursor;
  if (c && !c.keys && c.x === x && c.y === y) return;
  const from = c ? cursorNow(performance.now()) : { x: x - 0.04, y: y + 0.05 };
  S.cursor = { x, y, fromX: from.x, fromY: from.y, t: performance.now(), born: c ? c.born : performance.now() };
}
// 开着：绿色光标照着后台算好的路线游（step.glide：x、y 是 0–1，t 是秒；路线和快慢在 automation/glide.py）。
// 游的时候尖朝前、轻轻摆尾（不拖尾迹，用户的决定）；到了往前冲过一点再弹回停稳；停着时轻轻浮
export function glideTo(keys, key) {
  const c = S.cursor;
  S.glides = true;  // 后台给了路线 = 开着「显示操作效果」：按着挪时也画绿色光标
  if (c?.key === key) return;
  S.cursor = { keys, key, t: performance.now(), born: c ? c.born : performance.now(), dir: c?.dir ?? null, last: null };
}
// 中途接上一件正在做的事（全屏窗口是另开的一页、刷新、切帮手）：光标直接停在最后一个有位置的步骤上。
// 只看最后一步的话，最后一步是「放大看」「等一下」这类没有位置的，光标就不见了
export function placeCursor(d) {
  const i = (d.steps || []).findLastIndex((s) => s.at);
  if (i < 0) return;
  const st = d.steps[i], now = performance.now();
  aimAt(st.touch, st.at);
  if (st.glide?.length) {
    glideTo(st.glide, `${i + 1}|${st.glide[0]}|${st.glide[st.glide.length - 1]}`);
    S.cursor.t = now - (st.glide[st.glide.length - 1][2] + 1) * 1000;  // 已经游完、冲过头那一下也弹完了
  } else {
    moveCursor(st.at[0], st.at[1]);
    S.cursor.t = now - CURSOR_MS;
  }
  S.cursor.born = now - 1000;
}
export function cursorNow(now) {
  const c = S.cursor;
  if (c.keys) {
    const ks = c.keys, el = (now - c.t) / 1000, end = ks[ks.length - 1][2];
    if (el >= end) return { x: ks[ks.length - 1][0], y: ks[ks.length - 1][1], p: 1, still: el - end };
    let k = 1;
    while (k < ks.length - 1 && ks[k][2] < el) k++;
    const [x0, y0, t0] = ks[k - 1], [x1, y1, t1] = ks[k], r = (el - t0) / ((t1 - t0) || 1);
    return { x: x0 + (x1 - x0) * r, y: y0 + (y1 - y0) * r, p: el / end, still: -1 };
  }
  const p = Math.min(1, (now - c.t) / CURSOR_MS), e = ease(p);
  const bend = Math.sin(Math.PI * e) * 0.12;
  const dx = c.x - c.fromX, dy = c.y - c.fromY;
  return { x: c.fromX + dx * e - dy * bend, y: c.fromY + dy * e + dx * bend, p };
}
const DART_COLOR = "rgb(47,201,142)";
export const TIP_REST = -Math.PI / 2 - 0.36;  // 形状里箭头尖朝的方向（左上偏上）：停着、刚出现时就这样
const DART = (() => {  // 三角「飞镖」的轮廓（贝塞尔：点、进来的手柄、出去的手柄），绕点击点转 20° 让左边竖直
  const raw = [[[55, 30], [0, 0], [-7, -2]], [[43, 41], [-1, -8], [0, 0]], [[64, 98], [0, 0], [3, 8]], [[77, 99], [-4, 7], [0, 0]],
    [[86, 79], [0, 0], [2, -4]], [[95, 70], [-4, 2], [0, 0]], [[108, 63], [0, 0], [7, -4]], [[107, 50], [7, 3], [0, 0]]];
  const a = 20 * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), turn = ([x, y]) => [x * c - y * s, x * s + y * c];
  return raw.map(([v, ti, to]) => [turn([v[0] - 55, v[1] - 30]), turn(ti), turn(to)]);
})();
// 变成触点用的两个轮廓（点一一对应）：飞镖，和尖对着最前面的圆（半径 1）。录像里同一套在 broadcast/cursor.py
const OUTLINE = DART.flatMap((a, i) => {
  const b = DART[(i + 1) % DART.length], p1 = [a[0][0] + a[2][0], a[0][1] + a[2][1]], p2 = [b[0][0] + b[1][0], b[0][1] + b[1][1]];
  return Array.from({ length: 8 }, (_, k) => { const t = k / 8, v = 1 - t; return [0, 1].map((j) => v ** 3 * a[0][j] + 3 * v * v * t * p1[j] + 3 * v * t * t * p2[j] + t ** 3 * b[0][j]); });
});
const DOT = (() => {
  const step = OUTLINE.map((p, i) => { const q = OUTLINE[(i + 1) % OUTLINE.length]; return Math.hypot(q[0] - p[0], q[1] - p[1]); });
  const all = step.reduce((a, b) => a + b, 0);
  const way = Math.sign(OUTLINE.reduce((n, p, i) => { const q = OUTLINE[(i + 1) % OUTLINE.length]; return n + p[0] * q[1] - q[0] * p[1]; }, 0));
  let along = 0;
  return step.map((d) => { const a = TIP_REST + way * along / all * Math.PI * 2; along += d; return [Math.cos(a), Math.sin(a)]; });
})();
// m：0 是飞镖，1 是没按着的触点，中间是变形的样子
export function drawMorph(ctx, x, y, rot, s, m) {
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(s, s);
  ctx.beginPath();
  OUTLINE.forEach((p, i) => ctx.lineTo(...[0, 1].map((j) => p[j] * 0.27 * (1 - m) + DOT[i][j] * IDLE_RADIUS * m)));
  ctx.closePath();
  ctx.shadowColor = `rgba(47,201,142,${1 - m})`; ctx.shadowBlur = 26 * 0.27 * s * (1 - m);
  ctx.fillStyle = `rgba(47,201,142,${1 - (1 - IDLE_ALPHA) * m})`; ctx.fill();
  ctx.shadowBlur = 0; ctx.lineWidth = 5 * 0.27 * (1 - m) + 3 * m; ctx.strokeStyle = "#fff"; ctx.lineJoin = "round"; ctx.stroke();
  ctx.restore();
}
export function drawDart(ctx, x, y, rot, s) {
  const k = 0.27 * s;
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(k, k);
  ctx.beginPath(); ctx.moveTo(...DART[0][0]);
  DART.forEach((a, i) => { const b = DART[(i + 1) % DART.length]; ctx.bezierCurveTo(a[0][0] + a[2][0], a[0][1] + a[2][1], b[0][0] + b[1][0], b[0][1] + b[1][1], b[0][0], b[0][1]); });
  ctx.closePath(); ctx.shadowColor = DART_COLOR; ctx.shadowBlur = 26 * k; ctx.fillStyle = DART_COLOR; ctx.fill();
  ctx.shadowBlur = 0; ctx.lineWidth = 5; ctx.strokeStyle = "#fff"; ctx.lineJoin = "round"; ctx.stroke(); ctx.fill();
  ctx.restore();
}
