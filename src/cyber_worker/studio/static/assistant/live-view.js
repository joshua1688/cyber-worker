// 直播画面：接上画面流、一帧帧画出来，没画面时写明在后台干活
import { active, css, doing, ONLY, S } from "./core.js";
import { CURSOR, CURSOR_MS, cursorNow, drawDart, drawMorph, TIP_REST } from "./cursor.js";
import { canvas, head, live } from "./dom.js";
import {
  CLICK_MS,
  DRAG_SLOP,
  drawClick,
  drawDrag,
  drawHold,
  drawHover,
  fxAlive,
  LABEL_FADE,
  LABEL_MS,
  labelAlive,
  PRESS_FADE_MS,
  TURN_MIN,
  TYPED_FADE,
  TYPED_MS,
  typedAlive,
  typedText,
} from "./effects.js";
import { over, placeOver } from "./goal.js";
import { placeLive } from "./layout.js";
import { onState } from "./run.js";
import { drawShot } from "./shot-frame.js";
import { drawTouch, morphNow } from "./touch-points.js";
import { calmMotion, sync } from "./window.js";
import { wkBusy } from "./workers.js";
export const LIVE_LINGER_MS = 1500;  // 做完后直播窗再留这么久：最后一个动作的结果（按完「=」出来的 2）传过来，扫一眼再收
export const FPS = 60;
export function closeStream() {
  if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
}
// 任务结束：结果已经写在聊天窗里，直播窗看完最后一帧就自己收起。你正指着它、拖着它就等你松开
export function hideLive(run) {
  if (S.run !== run || !S.liveOpen || active(run.data) || S.full || S.stayLive || S.term) return;  // 全屏时留着，你自己退；新手引导等你点下一步
  if (live.matches(":hover") || head.classList.contains("dragging")) { setTimeout(() => hideLive(run), 500); return; }
  const done = () => { if (S.run === run && !active(run.data)) { S.liveOpen = false; sync(); } };
  if (calmMotion()) { done(); return; }
  live.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(10px) scale(.94)" }],
    { duration: 240, easing: "ease-in" }).onfinish = done;
}
export function openStream() {
  closeStream();
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/assistant/live${ONLY}`);
  ws.binaryType = "blob";
  ws.onmessage = async (e) => {
    if (typeof e.data === "string") { onState(JSON.parse(e.data)); S.stateSeen = true; return; }
    const seq = S.frameSeq = (S.frameSeq || 0) + 1;
    const img = await createImageBitmap(e.data);
    if (seq < (S.shownSeq || 0)) { img.close?.(); return; }  // 解码有快有慢：晚到的旧帧不盖新帧
    S.shownSeq = seq;
    S.image?.close?.();
    S.image = img;
    live.querySelector(".lv-none").hidden = true;  // 有画面了
    const ratio = img.width / img.height;
    if (Math.abs(ratio - S.ratio) > 0.01) { S.ratio = ratio; if (S.liveOpen) placeLive(); }
    drawLive();
  };
  ws.onclose = () => { S.ws = null; if (active(S.run?.data) || wkBusy().length) setTimeout(openStream, 1000); };
  S.ws = ws;
}
const STAGE_W = 1920;  // 和标注层（goal.js OV_W）、录像（DRAW_WIDTH）同一个排版宽度

// ---------- 直播画面：真实画面，上面只叠当前动作（光标、波纹、目标框、标签）。
// 不画步骤序号和连线：页面一变，标在旧位置上的序号就指错了；序号在右边的规划链和保存好的工作流里看 ----------
export function drawLive() {
  if (!S.liveOpen) return;
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  if (!W || !H) return;
  ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H);
  const img = S.image;
  if (!img) {
    over.hidden = true;
    ctx.fillStyle = "#fff"; ctx.font = `${14 * (W / 600)}px "CW Ellipsis", sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const d = S.run?.data;
    const say = !active(d) ? "开始干活后这里显示操作"
      : d.live || doing(d) && d.steps?.some((x) => x.at) ? "正在准备虚拟屏…" : "这个帮手在后台干活，没有画面";
    ctx.fillText(say, W / 2, H / 2);
    return;
  }
  // 不变形：按比例放进窗口。比例只差一点点（取整造成的）就铺满，免得边上露出一条细黑边
  const fit = Math.min(W / img.width, H / img.height), fill = Math.max(W / img.width, H / img.height);
  const k = fill / fit < 1.03 ? fill : fit;
  ctx.imageSmoothingQuality = "high";  // 放大到全屏时字边更清楚
  const cast = S.backdrop?.(ctx, W, H, img);  // 新手引导：只取正在用的窗口，放在风景前面（onboard-scene.js）
  const { iw, ih, ox, oy } = cast || { iw: img.width * k, ih: img.height * k, ox: (W - img.width * k) / 2, oy: (H - img.height * k) / 2 };
  if (!cast) ctx.drawImage(img, ox, oy, iw, ih);
  placeOver(ox, oy, iw, ih);
  const d = S.run?.data;
  if (!d) return;
  const X = (v) => ox + v * iw, Y = (v) => oy + v * ih;
  // 光标、点击波纹、标签按画面的实际大小缩放（1920 宽的画面上和屏幕上一样大）：并排、居中、全屏三种大小看着一样
  const u = iw / STAGE_W;
  const running = active(d);
  const cur = d.steps[d.steps.length - 1];
  const now = performance.now();
  const pos = S.cursor ? cursorNow(now) : null;
  if (d.status === "failed" && cur?.at) {  // 停在出错的这一步
    ctx.strokeStyle = css("--danger"); ctx.lineWidth = 2 * u;
    ctx.beginPath(); ctx.arc(X(cur.at[0]), Y(cur.at[1]), 14 * u, 0, 7); ctx.stroke();
  }
  const pill = (text, cx, cy, alpha, accent) => {  // 和操作效果的标签同一个样子（accent：左边一个彩色小圆点）
    const v = u, dot = accent ? 14 * v : 0;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.font = `${13 * v}px "CW Ellipsis", sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const tw = ctx.measureText(text).width + 24 * v + dot;
    const lx = cx ?? ox + iw / 2, ly = cy ?? oy + ih - 24 * v;
    ctx.fillStyle = "rgba(24,24,27,.88)"; ctx.strokeStyle = "rgba(255,255,255,.24)"; ctx.lineWidth = v;
    ctx.beginPath(); ctx.roundRect(lx - tw / 2, ly - 13 * v, tw, 26 * v, 13 * v); ctx.fill(); ctx.stroke();
    if (accent) { ctx.fillStyle = accent; ctx.beginPath(); ctx.arc(lx - tw / 2 + 16 * v, ly, 4 * v, 0, 7); ctx.fill(); }
    ctx.fillStyle = "#fff"; ctx.fillText(text, lx + dot / 2, ly);
    ctx.restore();
    return tw;
  };
  drawShot(ctx, { x: ox, y: oy, w: iw, h: ih }, u, now, img, pill);
  S.hovers = S.hovers.filter((h) => now - h.t < h.ms + 300);
  for (const h of S.hovers) drawHover(ctx, X(h.x), Y(h.y), now - h.t, Math.min(1, (now - h.t) / 150, (h.t + h.ms + 300 - now) / 300), u);
  S.ripples = S.ripples.filter((r) => now - r.t < (r.double ? 600 : CLICK_MS));
  for (const r of S.ripples) drawClick(ctx, X(r.x), Y(r.y), (now - r.t) / (r.double ? 600 : CLICK_MS), u, r.color, r.double);
  // 按住不放（和执行时屏幕上的一样）：原地是长按（进度弧一秒转满，满了停着），挪开了就是拖动（起点一个点，沿光标走过的路画线，光标处一个圈）；松手后淡出
  const press = (p, a) => {
    const pts = p.path.map(([x, y]) => [X(x), Y(y)]);
    p.dragged ||= pts.some(([x, y]) => Math.hypot(x - pts[0][0], y - pts[0][1]) > DRAG_SLOP * u);
    if (p.dragged) drawDrag(ctx, pts, a, u, p.color);
    else drawHold(ctx, pts[0][0], pts[0][1], ((p.released ?? now) - p.t) / 1000, a, u, p.color);
  };
  if (S.press) {
    const last = S.press.path[S.press.path.length - 1];
    if (pos && Math.hypot(pos.x - last[0], pos.y - last[1]) > 0.0005) S.press.path.push([pos.x, pos.y]);
    press(S.press, 1);
  }
  S.presses = S.presses.filter((p) => now - p.released < PRESS_FADE_MS);
  for (const p of S.presses) press(p, 1 - (now - p.released) / PRESS_FADE_MS);
  const finger = running && pos ? morphNow(now, pos) : 0;
  drawTouch(ctx, X, Y, u, now, finger >= 1 ? pos : null);
  if (finger >= 1) { /* 触屏：手指已经画了 */ } else if (running && pos && S.cursor.keys && !S.cursor.arrow) {  // 绿色光标
    const c = S.cursor, px = X(pos.x), py = Y(pos.y);
    const sp = c.last ? Math.hypot(px - c.last[0], py - c.last[1]) : 0;  // 这一帧挪了多少（画布像素）
    // 朝向只跟够大的挪动转（TURN_MIN）：看着补的那一两个像素、往回拉一下不让它掉头
    if (!c.turnFrom) c.turnFrom = [px, py];
    if (pos.still < 0 && Math.hypot(px - c.turnFrom[0], py - c.turnFrom[1]) > TURN_MIN * u) {
      c.dir = Math.atan2(py - c.turnFrom[1], px - c.turnFrom[0]);
      c.turnFrom = [px, py];
    }
    c.last = [px, py];
    const calm = 1 - finger, w = Math.min(1, sp / (6 * u)) * calm, dir = c.dir ?? TIP_REST;
    let ox2 = 0, oy2 = 0, tilt = 0;
    if (pos.still >= 0 && pos.still < 0.4) { const o = 6 * u * Math.exp(-pos.still / 0.1) * Math.sin(pos.still * Math.PI * 2 / 0.26); ox2 = Math.cos(dir) * o; oy2 = Math.sin(dir) * o; }  // 冲过一点点再弹回（只是样子，按的是目标）
    if (pos.still > 0.3) { const fa = Math.min(1, (pos.still - 0.3) / 0.6), ang = (pos.still - 0.3) / 4 * Math.PI * 2; ox2 = Math.sin(ang) * 2 * u * fa; oy2 = -Math.sin(ang * 2) * 1.5 * u * fa; tilt = Math.sin(ang) * 0.03 * fa; }  // 停着轻轻浮
    ctx.save(); ctx.globalAlpha = Math.min(1, (now - c.born) / 200);
    const rot = dir - TIP_REST + Math.sin(now / 1000 * 8) * 0.07 * w + tilt * calm;
    if (finger) drawMorph(ctx, px + ox2 * calm, py + oy2 * calm, rot, u, finger);
    else drawDart(ctx, px + ox2, py + oy2, rot, u);
    ctx.restore();
  } else if (running && pos) {  // 光标：系统的箭头图案，大小固定，不跟窗口放大
    ctx.save();
    ctx.globalAlpha = Math.min(1, (now - S.cursor.born) / 200);
    const px = X(pos.x), py = Y(pos.y);
    if (CURSOR.img) {
      const w = CURSOR.w * u, h = CURSOR.h * u;
      ctx.drawImage(CURSOR.img, px - CURSOR.hx * w, py - CURSOR.hy * h, w, h);
    } else {
      ctx.translate(px, py); ctx.scale(u, u);
      ctx.fillStyle = "#000"; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1; ctx.lineJoin = "round";
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(0, 16); ctx.lineTo(4, 12.5); ctx.lineTo(7, 19); ctx.lineTo(9.5, 18); ctx.lineTo(6.5, 11.5); ctx.lineTo(11.5, 11.5); ctx.closePath(); ctx.fill(); ctx.stroke();
    }
    ctx.restore();
  }
  // 标签放在光标右下方（第一行鼠标的，第二行键盘的），出不了画面
  const beside = (text, x, y, row, accent) => {
    ctx.font = `${13 * u}px "CW Ellipsis", sans-serif`;
    const half = (ctx.measureText(text).width + 24 * u + (accent ? 14 * u : 0)) / 2, gap = 6 * u;
    return [Math.min(Math.max(X(x) + 20 * u + half, ox + half + gap), ox + iw - half - gap),
      Math.min(Y(y) + (14 + row * 30) * u, oy + ih - 19 * u)];
  };
  // 打字的标签紧挨在输入光标下面，下面放不下放上面；放得下就不出设备的画面
  const byCaret = (text, [x, top, bottom], area, accent) => {
    ctx.font = `${13 * u}px "CW Ellipsis", sans-serif`;
    const half = (ctx.measureText(text).width + 24 * u + (accent ? 14 * u : 0)) / 2, gap = 6 * u;
    let [left, right] = area ? [X(area[0]), X(area[0] + area[2])] : [ox, ox + iw];
    if (right - left < 2 * (half + gap)) [left, right] = [ox, ox + iw];
    const below = Y(bottom) + 19 * u;
    return [Math.min(Math.max(X(x) - 12 * u + half, left + half + gap), right - half - gap),
      below + 13 * u <= oy + ih ? below : Y(top) - 19 * u];
  };
  S.tags = S.tags.filter((g) => now < g.until + 300);
  for (const g of S.tags) {
    if (!g.text) continue;
    const [cx, cy] = g.caret ? byCaret(g.text, g.caret, g.touch, g.accent) : beside(g.text, g.x, g.y, g.row, g.accent);
    pill(g.text, cx, cy, Math.max(0, Math.min(1, (now - g.t) / 100 + 0.2, (g.until + 300 - now) / 300)), g.accent);
  }
  const typing = running && typedAlive(now);
  if (running && labelAlive(now) && !typing && !S.full) pill(S.label.text, null, null, Math.min(1, (now - S.label.t) / 180, (S.label.t + LABEL_MS + LABEL_FADE - now) / LABEL_FADE));  // 步骤名放底部居中，不挡操作；换字时淡入，停一会儿淡出（全屏时在字幕里，不画）
  if (typing) {  // 打字的标签跟着输入光标；程序不报光标在哪就放鼠标右下方，也没有鼠标位置就放底部。全屏（录像场景总是全屏）也画
    const text = typedText(S.typed.text);
    const [cx, cy] = S.typed.caret ? byCaret(text, S.typed.caret, S.typed.touch) : pos ? beside(text, pos.x, pos.y, 1) : [null, null];
    pill(text, cx, cy, Math.min(1, (now - S.typed.t) / 100 + 0.2, (S.typed.last + TYPED_MS + TYPED_FADE - now) / TYPED_FADE));
  }
}
// 限帧：只在开着、在干活、页面在前台时才动
let raf = 0, nextAt = 0;
function frame(t) {
  raf = 0;
  const n = performance.now();  // 平时有新画面才重画，只有动画进行时才逐帧
  const moving = S.ripples.length || (S.cursor && n - S.cursor.t < CURSOR_MS) || (S.cursor?.keys && active(S.run?.data)) || labelAlive(n) || typedAlive(n) || fxAlive(n);  // 绿色光标停着也轻轻浮
  if (!S.liveOpen || document.hidden || !moving) { drawLive(); return; }
  if (t >= nextAt) { nextAt = t + 1000 / FPS - 4; drawLive(); }
  raf = requestAnimationFrame(frame);
}
export function wake() { if (!raf) raf = requestAnimationFrame(frame); }
document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });
