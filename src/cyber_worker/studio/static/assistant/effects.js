// 直播画面上的操作效果和音效：点击涟漪、长按圈、拖动、按键和打字的标签
import { quiet } from "./bubbles.js";
import { audible, esc, S, SCENE } from "./core.js";
import { cursorNow } from "./cursor.js";
import { body } from "./dom.js";
import { wake } from "./live-view.js";
import { addShot, shotAlive } from "./shot-frame.js";
import { held } from "./takeover.js";
import { addTouch, moveTouch, touchAlive } from "./touch-points.js";
import { fresh } from "./voice.js";
function sound(event) {
  if (SCENE || !audible() || quiet() || mediaPlaying()) return;  // 场景页不出声：声音由你看的那一页放，录像里的由后台按帮手合成
  fetch("/api/assistant/sound", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(event),
  }).catch(() => { /* 听不到声音不影响看 */ });
}
// 声音按每一个真实操作出（点一下、按一个键、打一个字、滚轮一下），不按步骤：后台每做一下记一条（d.ops，编号递增）
const opSound = (o) => (o.kind === "type" ? { kind: "type", text: o.text } : o.kind === "key" ? { kind: "key", label: o.label }
  : o.kind === "shutter" ? { kind: "shutter" } : o.kind === "scroll" ? { kind: "scroll", dy: o.dy || (o.dx ? 0 : 3), dx: o.dx || 0 }
  : { kind: o.kind || "click", button: o.button || "left", count: o.count || 1 });
const OPS_FRESH_S = 2;  // 页面刚接上这件事（后台派的、刷新后）：这么多秒内做的操作照样出声，更早的不补放
export function opsEffect(run, d) {
  const ops = d.ops || [], last = ops.length ? ops[ops.length - 1].n : 0;
  if (run.opsSeen == null) run.opsSeen = ops.filter((o) => !(o.age < OPS_FRESH_S)).reduce((n, o) => Math.max(n, o.n), 0);
  const fresh = ops.filter((o) => o.n > run.opsSeen);
  run.opsSeen = Math.max(run.opsSeen, last);
  // 一下一声、一下一个特效，隔开一点；按着挪的位置（move）不出声、不占间隔，排在它前面那下之后
  let k = 0;
  for (const o of fresh) {
    if (o.you) continue;  // 你自己在输入框里打的字：只进录像和直播的声音，这一页不响、不画
    // 带上哪件事的第几下：几个页面（全屏窗口和原页面）同时在看，后台同一下只放一次
    const quietly = ["move", "touch", "frame"].includes(o.kind);
    // 快门排在后面一点（框要亮够久，age 是负的）：到那一刻再闪、再响
    const at = o.kind === "shutter" ? Math.max(0, -o.age * 1000) : k * 45, go = () => { if (!quietly) sound({ ...opSound(o), run: d.id || run.id || "", n: o.n }); opFx(o); wake(); };
    if (!quietly && o.kind !== "shutter") k++;
    if (at) setTimeout(go, at); else go();
  }
}
// 操作特效，和「执行」时真实屏幕上的一样（automation/io/effects.py 的 EffectBoard）：画在光标那里，一个真实操作一个。
// 颜色：左键绿、右键橙、中键蓝；标签在光标右下方，第一行是鼠标的（双击、右键、长按、拖动、滚动、悬停），第二行是键盘的
const BUTTON_COLOR = { left: "rgb(33,196,94)", right: "rgb(245,158,10)", middle: "rgb(56,189,247)" };
const BUTTON_TEXT = { right: "右键", middle: "中键" };
const HOVER_COLOR = BUTTON_COLOR.middle;
export const DRAG_SLOP = 8, PRESS_FADE_MS = 600, HOVER_MS = 1000, KBD_MS = 1200, WHEEL_MS = 800;
export function resetFx() {
  S.ripples = []; S.press = null; S.presses = []; S.tags = []; S.wheel = null; S.kbd = null; S.hovers = []; S.touches = []; S.focus = null; S.shot = null;
}
export function tag(text, x, y, ms, accent, row = 0) {  // 鼠标旁的小标签：ms 之后 0.3 秒淡出
  const t = performance.now();
  S.tags = S.tags.filter((g) => g.row !== row);  // 同一行只留最新的一个，不叠在一起
  const g = { text, x, y, t, until: t + ms, accent, row };
  S.tags.push(g);
  return g;
}
const HAND_MS = 60;  // 按着挪时光标从上一个位置走到新位置用多久
export const TURN_MIN = 5;  // 光标挪了这么多（点，按画布缩放）才转朝向
function opFx(o) {
  if (o.kind === "frame" || o.kind === "shutter") { addShot(o); return; }  // 截图：光标移过去、拉出框（shot-frame.js）
  if (o.kind === "type") S.focus = S.typed;  // 活动区域：打字、按键时是输入光标，一用鼠标、手指就换成它们
  else if (o.kind !== "key") S.focus = null;
  if (o.kind === "touch" || o.touch) {  // 触屏：照手指的真实轨迹画，不画鼠标的波纹和滚动标签
    addTouch(o);
    if (o.kind !== "key" && o.kind !== "type") return;
  }
  if (o.kind === "move") moveTouch(o);
  if (o.kind === "move") {  // 按着挪：光标照真实位置走；这一步的光标不再照步骤的位置摆（S.hand）。按着的路线在 drawLive 里跟着光标记
    const c = S.cursor, from = c ? cursorNow(performance.now()) : { x: o.x, y: o.y };
    const now = performance.now(), born = c ? c.born : now;
    S.cursor = !S.glides ? { x: o.x, y: o.y, fromX: from.x, fromY: from.y, t: now, born }  // 「显示操作效果」关着：系统箭头
      : { keys: [[from.x, from.y, 0], [o.x, o.y, HAND_MS / 1000]], key: `hand|${o.n}`, t: now, born, dir: c?.dir ?? null,
        last: c?.last ?? null, turnFrom: c?.turnFrom ?? null };
    S.hand = S.stepKey;
    return;
  }
  if (!S.cursor || o.kind === "type") return;  // 打字的标签跟着步骤里打出来的字走（typedEffect）
  const now = performance.now(), { x, y } = cursorNow(now), button = o.button || "left", color = BUTTON_COLOR[button] || CLICK_COLOR;
  if (o.kind === "click" || o.kind === "double") {
    S.ripples.push({ x, y, t: now, color, double: o.kind === "double" });
    const text = o.kind === "double" ? `${BUTTON_TEXT[button] || ""}双击` : BUTTON_TEXT[button];
    if (text) tag(text, x, y, 600, color);
  } else if (o.kind === "press") {
    S.press = { x, y, t: now, color, path: [[x, y]], released: null };
  } else if (o.kind === "release") {
    const p = S.press;
    if (!p) return;
    p.path.push([x, y]);
    p.released = now;
    S.presses.push(p);
    S.press = null;
    tag(p.dragged ? "拖动" : `长按 ${((now - p.t) / 1000).toFixed(1)} 秒`, x, y, 700, color);
  } else if (o.kind === "scroll") {
    const w = S.wheel, dy = o.dy || 0, dx = o.dx || 0;
    const same = w && now < w.tag.until + 600 && w.dy * dy >= 0 && w.dx * dx >= 0;
    S.wheel = same ? w : { dy: 0, dx: 0, tag: tag("", x, y, WHEEL_MS, HOVER_COLOR) };
    S.wheel.dy += dy; S.wheel.dx += dx;
    const parts = [S.wheel.dy && `${S.wheel.dy > 0 ? "↓" : "↑"} ${Math.abs(S.wheel.dy)}`, S.wheel.dx && `${S.wheel.dx > 0 ? "→" : "←"} ${Math.abs(S.wheel.dx)}`].filter(Boolean);
    Object.assign(S.wheel.tag, { text: `滚动  ${parts.join("  ") || "0"}`, x, y, until: now + WHEEL_MS });
    if (!S.tags.includes(S.wheel.tag)) S.tags.push(S.wheel.tag);
  } else if (o.kind === "key") {
    const k = S.kbd && now < S.kbd.tag.until + 1000 ? S.kbd : { items: [], tag: tag("", x, y, KBD_MS, "rgb(230,230,230)", 1) };
    k.items = [...k.items, keyName(o.label || "")].slice(-3);
    Object.assign(k.tag, { text: `按键  ${k.items.join(" → ")}`, x, y, until: now + KBD_MS, caret: S.focus?.caret, touch: S.focus?.touch });
    if (!S.tags.includes(k.tag)) S.tags.push(k.tag);
    S.kbd = k;
    S.typed = null;  // 键盘那一行换成按键
  } else if (o.kind === "hover") {
    S.hovers.push({ x, y, t: now, ms: HOVER_MS });
    tag("悬停", x, y, HOVER_MS, HOVER_COLOR);
  }
}
// 按键的名字照执行时的写法：ctrl+v → Ctrl + V
const keyName = (k) => String(k).split("+").map((p) => (p.length === 1 ? p.toUpperCase()
  : { cmd: "⌘", command: "⌘", ctrl: "Ctrl", control: "Ctrl", alt: "Alt", option: "⌥", shift: "Shift", enter: "Enter", return: "Enter",
    esc: "Esc", escape: "Esc", space: "空格", tab: "Tab", backspace: "Backspace", delete: "Delete" }[p.toLowerCase()] || p)).join(" + ");
export const fxAlive = (now) => S.ripples.length || S.press || S.presses.length || S.hovers.length || touchAlive(now) || shotAlive(now)
  || S.tags.some((g) => now < g.until + 300);
// 打字效果，和真实执行时屏幕上的一样（automation/io/effects.py）：每个字一声青轴，鼠标右下方的标签逐字变长
export const TYPED_MS = 1200, TYPED_FADE = 300, TYPED_MAX = 16;
// 底部的步骤名：出现后停 2 秒再淡出，和系统「短提示」（Android Toast.LENGTH_SHORT）一样长，淡出 200ms
export const LABEL_MS = 2000, LABEL_FADE = 200;
export const labelAlive = (now) => S.label && now - S.label.t < LABEL_MS + LABEL_FADE;
export function typedEffect(steps, before) {
  steps.forEach((step, i) => {
    const had = before?.steps[i]?.typed || "", now = step.typed || "";
    if (now.length <= had.length) return;
    S.typed = { text: now, t: S.typed?.step === i ? S.typed.t : performance.now(), last: performance.now(), step: i, caret: step.caret, touch: step.touch };
    S.focus = S.typed;
    S.tags = S.tags.filter((g) => g.row !== 1); S.kbd = null;  // 键盘那一行换成打的字
  });
}
export const typedText = (t) => `输入  ${t.length <= TYPED_MAX ? t : `…${t.slice(1 - TYPED_MAX)}`}`.replaceAll("\n", "⏎");
export const typedAlive = (now) => S.typed && now - S.typed.last < TYPED_MS + TYPED_FADE;
// 点击效果，和真实执行时屏幕上的一样（automation/io/effects.py 的 _Click、_ring、_dot）：白描边的绿圈向外扩 + 中心一个点
export const CLICK_MS = 500;
const CLICK_COLOR = "rgb(33,196,94)";
export function drawClick(ctx, x, y, t, s, color = CLICK_COLOR, double = false) {
  const e = 1 - (1 - t) ** 3;
  const ring = (c, width, alpha, r = (8 + 24 * e) * s) => {
    ctx.globalAlpha = alpha; ctx.strokeStyle = c; ctx.lineWidth = width;
    ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.stroke();
  };
  const dot = (color, r, alpha) => {
    ctx.globalAlpha = alpha; ctx.fillStyle = color;
    ctx.beginPath(); ctx.arc(x, y, r * s, 0, 7); ctx.fill();
  };
  ctx.save();
  ring("#fff", 5 * s, (1 - t) * 0.85);
  ring(color, 3 * s, 1 - t);
  if (double) {  // 第二圈稍晚一点、小一点：两下点击
    const t2 = Math.max(0, t - 0.25) / 0.75, r2 = (6 + 16 * (1 - (1 - t2) ** 3)) * s;
    if (t2 > 0) { ring("#fff", 4.5 * s, (1 - t2) * 0.85, r2); ring(color, 2.5 * s, 1 - t2, r2); }
  }
  const d = Math.max(0, 1 - 2 * t);
  dot("#fff", 6, d * 0.85);
  dot(color, 4.5, d);
  ctx.restore();
}
// 长按：淡淡一圈 + 进度弧（一秒转满一圈，满了就一直满着）+ 中心一个点
export function drawHold(ctx, x, y, held, a, s, color) {
  ctx.save();
  ctx.lineCap = "round";
  ctx.globalAlpha = 0.35 * a; ctx.strokeStyle = color; ctx.lineWidth = 2 * s;
  ctx.beginPath(); ctx.arc(x, y, 16 * s, 0, 7); ctx.stroke();
  const turn = Math.min(1, held) * Math.PI * 2;
  ctx.globalAlpha = a; ctx.lineWidth = 4 * s;
  ctx.beginPath(); ctx.arc(x, y, 16 * s, -Math.PI / 2, -Math.PI / 2 + Math.max(0.02, turn)); ctx.stroke();
  ctx.fillStyle = color;
  ctx.beginPath(); ctx.arc(x, y, 5 * s, 0, 7); ctx.fill();
  ctx.restore();
}
// 悬停：呼吸的一圈 + 中心一个点
export function drawHover(ctx, x, y, age, a, s) {
  ctx.save();
  ctx.globalAlpha = 0.8 * a; ctx.strokeStyle = HOVER_COLOR; ctx.fillStyle = HOVER_COLOR; ctx.lineWidth = 2.5 * s;
  ctx.beginPath(); ctx.arc(x, y, (13 + 4 * Math.sin(age / 1200 * Math.PI * 2)) * s, 0, 7); ctx.stroke();
  ctx.beginPath(); ctx.arc(x, y, 3.5 * s, 0, 7); ctx.fill();
  ctx.restore();
}
// 拖动：起点一个点、沿路的线（白边、按键颜色的芯）、末端一个圈；a = 不透明度（松手后淡出）
export function drawDrag(ctx, pts, a, s, color = CLICK_COLOR) {
  if (pts.length < 2) return;
  const [x0, y0] = pts[0], [x1, y1] = pts[pts.length - 1];
  ctx.save();
  ctx.lineCap = "round"; ctx.lineJoin = "round";
  for (const [ink, width, alpha] of [["#fff", 7 * s, 0.7], [color, 4 * s, 0.9]]) {
    ctx.globalAlpha = alpha * a; ctx.strokeStyle = ink; ctx.lineWidth = width;
    ctx.beginPath(); ctx.moveTo(x0, y0);
    for (const [x, y] of pts.slice(1)) ctx.lineTo(x, y);
    ctx.stroke();
  }
  ctx.globalAlpha = a; ctx.fillStyle = color;
  ctx.beginPath(); ctx.arc(x0, y0, 5 * s, 0, 7); ctx.fill();
  for (const [ink, width, alpha] of [["#fff", 5 * s, 0.85], [color, 3 * s, 1]]) {
    ctx.globalAlpha = alpha * a; ctx.strokeStyle = ink; ctx.lineWidth = width;
    ctx.beginPath(); ctx.arc(x1, y1, 12 * s, 0, 7); ctx.stroke();
  }
  ctx.restore();
}
