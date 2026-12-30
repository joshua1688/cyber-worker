// 手机、平板上的触点：按着是实心绿点带光，划过拖一条越来越细、越来越淡的尾巴，长按绕一圈进度，两根手指之间连虚线；没按着是淡淡的绿点。
// 录像里的同一套在 automation/broadcast/touch_points.py，改一边要改两边
import { S } from "./core.js";
const RGB = "47,201,142", COLOR = `rgb(${RGB})`;
const TRAIL_S = 0.4, TRAIL_BACK = 0.18, LIFT_S = 0.18,  // 抬起后尾巴先收回触点里，收完触点才变淡，两样不同时半透明
  TAIL_WIDTH = 15, TAIL_FULL = 70, TAIL_SMOOTH = 6, HIT_S = 0.8, HOLD_FROM = 0.4, HOLD_FULL = 1, SLOP = 0.006, LIVE_MAX = 60, TRAIL_POINTS = 20;
const MORPH_RATE = 20, MORPH_DONE = 0.004,  // 临界阻尼弹簧：约 0.25 秒到位，不回弹
   EDGE_SLACK = 0.005, SPREAD_S = 0.15, MERGE_S = 0.3, DOWN_RADIUS = 16;
const ease = (u) => { u = Math.min(1, Math.max(0, u)); return u * u * (3 - 2 * u); };
export const IDLE_RADIUS = 20, IDLE_ALPHA = 0.45;
const HIDE_AFTER = 2, HIDE_S = 0.6, SHOW_S = 0.15;  // 没操作 2 秒，淡点就自己隐去，不挡画面；一有动作马上回来
const down = (now) => S.touches.some((g) => g.live || (now - g.t) / 1000 <= Math.max(...g.contacts.map((c) => c[c.length - 1][2])));
// 光标的形态：0 是绿色光标，1 是手指的触点。进了触屏画面变触点，出来（多走一点才算，贴着边不来回变）变回光标。手指按着时一定在画面里
const contains = (a, x, y, e = 0) => x >= a[0] - e && x <= a[0] + a[2] + e && y >= a[1] - e && y <= a[1] + a[3] + e;
// 这一步要去的地方。去触屏外面的：游到画面边上才变回光标；换成了同一处的电脑窗口，没有边可过，马上变
export function aimAt(area, at) {
  const m = S.morph ||= { at: 0, v: 0, inside: false, t: null, area: null, leaving: false };
  if (area) { m.area = area; m.leaving = false; }
  else if (m.area) { m.leaving = true; if (contains(m.area, ...at)) m.area = null; }
}
export function morphNow(now, pos) {
  const m = S.morph ||= { at: 0, v: 0, inside: false, t: null, area: null, leaving: false }, held = down(now);
  m.inside = held || (!!m.area && contains(m.area, pos.x, pos.y, m.inside ? EDGE_SLACK : 0));
  if (m.leaving && !m.inside) m.area = null;
  const goal = +m.inside;
  if (m.t == null || held) { m.at = goal; m.v = 0; }  // 刚出现就在画面里、已经按下去了：不演变形
  else {  // 起步和收尾都慢慢来；中途掉头接着现在的快慢走
    const dt = (now - m.t) / 1000, off = m.at - goal, fade = Math.exp(-MORPH_RATE * dt), push = (m.v + MORPH_RATE * off) * dt;
    m.at = goal + (off + push) * fade; m.v = (m.v - MORPH_RATE * push) * fade;
    if (Math.abs(m.at - goal) < MORPH_DONE) { m.at = goal; m.v = 0; }
  }
  m.t = now;
  return Math.min(1, Math.max(0, m.at));
}
function idleShown(now, going) {  // 淡点此刻的浓淡（0 是隐去了）
  const h = S.idleDot ||= { shown: 1, busy: now, t: now };
  if (going || down(now)) h.busy = now;
  const dt = Math.max(0, now - h.t) / 1000;
  h.shown = Math.min(1, Math.max(0, h.shown + (now - h.busy > HIDE_AFTER * 1000 ? -dt / HIDE_S : dt / SHOW_S)));
  h.t = now;
  return ease(h.shown);
}
const far = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1]) > SLOP;
const pressed = () => S.touches.find((g) => g.live);
function settle(x, y) {  // 手指抬起后停在这儿：这一步的光标不再照步骤的位置摆
  const now = performance.now();
  S.cursor = { keys: [[x, y, 0], [x, y, 0]], key: `touch|${now}`, t: now, born: S.cursor?.born ?? now, dir: null, last: null };
  S.hand = S.stepKey;
}
// 一次操作里的触点按时间分组：同时按着的是几根手指（一组），抬起后再按下的是同一根手指的下一下（另一组）
function strokes(paths) {
  const groups = [];
  let end = 0;
  for (const path of [...paths].sort((a, b) => a[0][2] - b[0][2])) {
    if (groups.length && path[0][2] < end) groups[groups.length - 1].push(path); else groups.push([path]);
    end = Math.max(end, path[path.length - 1][2]);
  }
  return groups;
}
// 一个手势：{until 这次操作整个做完的时刻, t 开始的时刻, contacts 每根手指的轨迹 [[x, y, 秒]…], live 还按着（一步一步来的）}
export function addTouch(o) {
  const t = performance.now(), live = pressed();
  if (o.kind === "touch") {
    const contacts = (o.contacts || []).filter((c) => c.length);
    if (!contacts.length) return;
    const until = t + Math.max(...contacts.map((c) => c[c.length - 1][2])) * 1000, groups = strokes(contacts);
    for (const group of groups) {
      const t0 = group[0][0][2];
      S.touches.push({ t: t + t0 * 1000, until, live: false, contacts: group.map((c) => c.map(([x, y, s]) => [x, y, s - t0])) });
    }
    const last = groups[groups.length - 1][0];
    settle(...last[last.length - 1].slice(0, 2));
  } else if (o.kind === "press" && o.x != null) {
    if (live) live.live = false;
    S.touches.push({ t, contacts: [[[o.x, o.y, 0]]], live: true, until: t });
    settle(o.x, o.y);
  } else if (o.kind === "release" && live) {
    const path = live.contacts[0], [x, y] = o.x != null ? [o.x, o.y] : path[path.length - 1];
    path.push([x, y, (t - live.t) / 1000]);
    live.live = false;
    settle(x, y);
  }
}
export function moveTouch(o) {
  const g = pressed();
  if (g) g.contacts[0].push([o.x, o.y, (performance.now() - g.t) / 1000]);
}
export function touchAlive(now) {
  S.touches = S.touches.filter((g) => (g.live ? (now - g.t) / 1000 < LIVE_MAX
    : now < Math.max(g.until, g.t + Math.max(...g.contacts.map((c) => c[c.length - 1][2])) * 1000) + HIT_S * 1000));
  return S.touches.length > 0;
}
function place(path, el) {
  if (el <= path[0][2]) return path[0];
  for (let i = 1; i < path.length; i++) {
    const [x0, y0, t0] = path[i - 1], [x1, y1, t1] = path[i];
    if (el < t1) { const r = (el - t0) / ((t1 - t0) || 1); return [x0 + (x1 - x0) * r, y0 + (y1 - y0) * r]; }
  }
  return path[path.length - 1];
}
function fingers(g, now) {
  const el = (now - g.t) / 1000, out = [];
  const first = g.contacts[0];
  for (let [n, path] of g.contacts.entries()) {
    const end = path[path.length - 1];
    if (g.live) path = [...path, [end[0], end[1], Math.max(el, end[2])]];
    const t0 = path[0][2], t1 = path[path.length - 1][2];
    if (el < t0 || el > t1 + HIT_S) continue;
    let [x, y] = place(path, el);
    const on = g.live || el <= t1, moved = path.some((p) => far(p, path[0]));
    if (n && el - t0 < SPREAD_S) {  // 从第一根手指分出来
      const k = 1 - (1 - (el - t0) / SPREAD_S) ** 2, [fx, fy] = place(first, el);
      x = fx + (x - fx) * k; y = fy + (y - fy) * k;
    }
    const back = moved ? TRAIL_BACK : 0, solid = on ? 1 : 1 - ease((el - t1 - back) / LIFT_S);
    const merge = n && !on ? Math.max(0, (el - t1 - back) / MERGE_S) : 1;
    if (merge < 1) {  // 尾巴收完后并回第一根
      const k = merge * merge, [fx, fy] = place(first, el);
      out.push({ x: x + (fx - x) * k, y: y + (fy - y) * k, on: false, solid, fade: 1 - merge, hold: 0, hit: null, trail: [] });
    }
    const still = path.findLast((p) => !far(p, path[0]))[2] - t0, since = Math.max(t0, on ? el - TRAIL_S : t1 - TRAIL_S * (1 - ease((el - t1) / TRAIL_BACK)));
    const held = still >= HOLD_FROM;
    out.push({ x, y, on, solid, lifted: !n && !on && solid > 0, moved,
      hold: on && held ? Math.min(1, g.live ? still / HOLD_FULL : (el - t0) / Math.min(HOLD_FULL, still)) : 0,
      hit: (!moved || held) && el - t0 < HIT_S ? (el - t0) / HIT_S : null,
      trail: !moved || since >= t1 || (n && el - t0 < SPREAD_S) ? [] : Array.from({ length: TRAIL_POINTS + 1 }, (_, i) => place(path, since + (Math.min(el, t1) - since) * i / TRAIL_POINTS)) });
  }
  return out;
}
// 尾巴：一整条，从触点往后越来越细、越来越淡；触点里面（半径 hole）不画，变淡时透不出来
function tail(ctx, points, u, hole) {
  let path = [points[0]];
  for (const p of points.slice(1)) if (Math.hypot(p[0] - path[path.length - 1][0], p[1] - path[path.length - 1][1]) > 0.5) path.push(p);
  for (let k = 0; k < TAIL_SMOOTH; k++)  // 拐弯处磨圆：每个点和前后两点取平均
    path = path.map((p, i) => (i && i < path.length - 1 ? [0, 1].map((j) => (path[i - 1][j] + 2 * p[j] + path[i + 1][j]) / 4) : p));
  const far = [0];
  for (let i = 1; i < path.length; i++) far.push(far[i - 1] + Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]));
  const n = path.length - 1, all = far[n], head = points[points.length - 1];
  if (all < 6 * u) return;
  const width = TAIL_WIDTH * u * Math.min(1, all / (TAIL_FULL * u)), left = [], right = [];
  path.forEach(([x, y], i) => {
    const a = path[Math.max(0, i - 1)], b = path[Math.min(n, i + 1)], d = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    const r = width * (far[i] / all) ** 0.85, nx = -(b[1] - a[1]) / d * r, ny = (b[0] - a[0]) / d * r;
    left.push([x + nx, y + ny]); right.unshift([x - nx, y - ny]);
  });
  const fill = ctx.createLinearGradient(...path[0], ...head);
  fill.addColorStop(0, `rgba(${RGB},0)`); fill.addColorStop(0.55, `rgba(${RGB},.2)`); fill.addColorStop(1, `rgba(${RGB},.62)`);
  ctx.save();
  ctx.beginPath(); ctx.rect(-1e5, -1e5, 2e5, 2e5); ctx.moveTo(head[0] + hole, head[1]); ctx.arc(...head, hole, 0, 7);
  ctx.clip("evenodd");
  ctx.beginPath(); [...left, ...right].forEach((p, i) => (i ? ctx.lineTo(...p) : ctx.moveTo(...p))); ctx.closePath();
  ctx.fillStyle = fill; ctx.fill();
  ctx.restore();
}
// idle：没按着时淡点在哪（光标此刻的位置）；不在触屏上就是 null
export function drawTouch(ctx, X, Y, u, now, idle) {
  touchAlive(now);
  const shown = idleShown(now, !idle || !(idle.p >= 1));
  let any = false;
  ctx.save();
  ctx.lineCap = "round";
  const line = (x0, y0, x1, y1) => { ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); };
  const circle = (x, y, r) => { ctx.beginPath(); ctx.arc(x, y, r * u, 0, 7); };
  const radius = (solid) => IDLE_RADIUS + (DOWN_RADIUS - IDLE_RADIUS) * solid;
  const dot = (x, y, solid) => {
    ctx.save();
    if (solid) { ctx.shadowColor = `rgba(${RGB},${solid})`; ctx.shadowBlur = 26 * u * solid; }
    ctx.fillStyle = `rgba(${RGB},${IDLE_ALPHA + (1 - IDLE_ALPHA) * solid})`;
    circle(x, y, radius(solid)); ctx.fill();
    ctx.restore();
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 3 * u; ctx.stroke();
  };
  const begun = S.touches.filter((g) => g.t <= now), newest = begun[begun.length - 1];
  if (idle && newest) {  // 连着划几下：淡点停在刚划完的那一下抬手的地方
    const [x, y] = place(newest.contacts[0], (now - newest.t) / 1000);
    idle = { ...idle, x, y };
  }
  // 又按下去了：同一根手指，上一下的触点和尾巴不留
  const groups = begun.map((g) => fingers(g, now).filter((f) => f.on || g === newest)), lifted = groups.flat().filter((f) => f.lifted);
  any = groups.flat().some((f) => f.on);
  for (const all of groups) {
    const down = all.filter((f) => f.on);
    if (down.length === 2) {
      ctx.strokeStyle = `rgba(${RGB},.55)`; ctx.lineWidth = 3 * u; ctx.setLineDash([4 * u, 9 * u]);
      line(X(down[0].x), Y(down[0].y), X(down[1].x), Y(down[1].y));
      ctx.setLineDash([]);
    }
    for (const f of all) {
      const x = X(f.x), y = Y(f.y);
      if (f.trail.length) tail(ctx, f.trail.map((p) => [X(p[0]), Y(p[1])]), u, radius(f.solid) * u);
      if (f.hit != null) { ctx.strokeStyle = `rgba(${RGB},${1 - f.hit})`; ctx.lineWidth = 4 * u; circle(x, y, 18 + 26 * f.hit); ctx.stroke(); }
      if (f.on) dot(x, y, 1);
      else if (f.fade) { ctx.save(); ctx.globalAlpha = f.fade; dot(x, y, f.solid); ctx.restore(); }
      if (f.hold) {
        ctx.lineWidth = 5 * u; ctx.strokeStyle = "rgba(0,0,0,.4)"; circle(x, y, 31); ctx.stroke();
        ctx.strokeStyle = COLOR; ctx.beginPath(); ctx.arc(x, y, 31 * u, -Math.PI / 2, -Math.PI / 2 + f.hold * Math.PI * 2); ctx.stroke();
      }
    }
  }
  if (idle && !any) {
    ctx.globalAlpha = shown * Math.min(1, (now - S.cursor.born) / 200);
    if (shown) dot(X(idle.x), Y(idle.y), Math.max(0, ...lifted.map((f) => f.solid)));
  } else for (const f of lifted) if (f.moved) { ctx.globalAlpha = f.solid; dot(X(f.x), Y(f.y), f.solid); }  // 紧接着划下一下：上一下的触点边变淡边消失
  ctx.restore();
}
