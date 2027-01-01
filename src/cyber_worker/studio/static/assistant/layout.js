// 直播窗放哪、多大：并排 / 居中、跟着窗口大小、拖标题栏挪
import { S } from "./core.js";
import { assist, canvas, head, input, live, snap } from "./dom.js";
import { goFull, setFull } from "./fullscreen.js";
import { drawLive, openStream } from "./live-view.js";
import { keepOpen, markSize, saveView, sync, working } from "./window.js";
export const GAP = 12;
const SNAP = 80;  // 拖回原位附近多少像素就贴回去
const ASSIST_W = 384;
export const MIN_LIVE_W = 300;

// ---------- 位置 ----------
// 直播窗默认和助手窗并排、一样高；可以放大，在页面居中
const TOP = 52;  // 顶栏高度
export const room = () => innerWidth - ASSIST_W - 16 - GAP - 16;
// 窗口比例跟着虚拟屏的画面走（加上标题栏），上下左右都没有黑边；虚拟屏的比例跟着你的屏幕，第一帧到了才知道
const CHROME = 2;  // 窗口上下、左右的边框合计
const HEAD = 46;
const fitWidth = (h) => Math.round((h - HEAD - CHROME) * S.ratio) + CHROME;
const fitHeight = (w) => Math.round((w - CHROME) / S.ratio) + HEAD + CHROME;
// 放的是终端、助手窗开着：字不能被助手窗盖住，摆在它左边
const TERM_W = 480;
const beside = () => S.term && S.open && !S.small && room() >= TERM_W;
function liveSize() {
  if (room() < MIN_LIVE_W) { const w = Math.min(ASSIST_W, innerWidth - 32); return { w, h: fitHeight(w) }; }
  if (S.small) {  // 和助手窗一样高，宽度随高度定；放不下就窄一点
    const h = assist.getBoundingClientRect().height || Math.min(450, innerHeight - 92);
    return { w: Math.min(fitWidth(h), room()), h };
  }
  if (beside()) return { w: Math.min(1000, room()), h: Math.min(640, innerHeight - 84) };
  const h = Math.min(fitHeight(Math.min(1000, innerWidth - 32)), innerHeight - 84);
  return { w: fitWidth(h), h };
}
function homeOf(w, h) {
  if (room() < MIN_LIVE_W) return { left: Math.max(8, innerWidth - 16 - w), top: 60 };  // 窄屏放不下并排，放到上面
  if (S.small) return { left: innerWidth - 16 - ASSIST_W - GAP - w, top: innerHeight - 16 - h };
  if (beside()) return { left: innerWidth - 16 - ASSIST_W - GAP - w, top: 64 };
  return { left: (innerWidth - w) / 2, top: 64 };  // 居中：大，在页面正中
}
export function placeLive() {
  if (S.full) { fitCanvas(); return; }  // 全屏时大小由样式定
  const { w, h } = liveSize();
  live.style.setProperty("--live-w", `${w}px`);
  live.style.setProperty("--live-h", `${h}px`);
  live.style.setProperty("--shape", S.ratio);  // 新手引导那个大小也照画面的比例（css/onboard.css .ob-live）
  const p = S.moved || homeOf(w, h);
  live.style.left = `${Math.round(Math.max(0, Math.min(p.left, innerWidth - w)))}px`;
  live.style.top = `${Math.round(Math.max(TOP, Math.min(p.top, innerHeight - h)))}px`;
  fitCanvas();
}
function fitCanvas() {
  const r = canvas.getBoundingClientRect();
  const k = devicePixelRatio || 1;
  const w = Math.round(r.width * k), h = Math.round(r.height * k);
  if (w && h && (canvas.width !== w || canvas.height !== h)) { canvas.width = w; canvas.height = h; }
  drawLive();
}

// 拖标题栏，只在页面里动；拖回原位附近出现虚线，松手贴回去
head.addEventListener("pointerdown", (e) => {
  if (e.target.closest("button") || e.button !== 0) return;
  const r = live.getBoundingClientRect();
  const dx = e.clientX - r.left, dy = e.clientY - r.top;
  const home = homeOf(r.width, r.height);
  head.setPointerCapture(e.pointerId);
  head.classList.add("dragging");
  Object.assign(snap.style, { left: `${home.left}px`, top: `${home.top}px`, width: `${r.width}px`, height: `${r.height}px` });
  let near = false;
  const move = (m) => {
    const left = Math.max(0, Math.min(m.clientX - dx, innerWidth - r.width));
    const top = Math.max(TOP, Math.min(m.clientY - dy, innerHeight - r.height));
    live.style.left = `${left}px`;
    live.style.top = `${top}px`;
    near = Math.abs(left - home.left) < SNAP && Math.abs(top - home.top) < SNAP;
    snap.hidden = !near;
    S.drop = { left, top };
  };
  const up = () => {
    head.removeEventListener("pointermove", move);
    head.removeEventListener("pointerup", up);
    head.removeEventListener("pointercancel", up);
    head.classList.remove("dragging");
    snap.hidden = true;
    if (S.drop) {
      S.moved = near ? null : S.drop;
      S.drop = null;
      placeLive();
    }
  };
  head.addEventListener("pointermove", move);
  head.addEventListener("pointerup", up);
  head.addEventListener("pointercancel", up);
});
function showLive(on) { S.liveOpen = on; S.liveClosedByUser = !on; saveView(); sync(); }
// 三格切换：并排小窗 / 居中中窗 / 全屏，现在是哪种就亮哪格
function setSize(size) {
  if (S.full) setFull(false);
  const small = size === "side";
  if (small !== !!S.small) {
    S.small = small;
    S.moved = null;  // 换大小后回到这个大小的默认位置
    markSize();
    saveView();
  }
  S.liveOpen = true; S.liveClosedByUser = false;
  if (!S.open) { S.open = true; S.openedAt = Date.now(); keepOpen(true); }  // 和全屏一样：切过去就能接着说话
  sync();
  input.focus();
}
// 命令 live.view：按钮（data-command）和助手说的「全屏」「放旁边」「收起」都走这里
Commands.on("live.view", ({ size }) => {
  if (size === "side" || size === "center") setSize(size);
  else if (size === "full") goFull();
  else if (size === "exit_full") setFull(false);
  else {
    showLive(size === "show");
    if (size === "show" && !S.ws) openStream();  // 手动打开：留着的显示器有画面就接上
    // 收起直播窗：借来的窗口（拖进来、说「搬进直播窗」的）放回你的屏幕；正在用它干活时不动
    if (size === "hide" && !working()) Commands.call("live.return_borrowed").then((r) => r?.say && toast(r.say)).catch(() => {});
  }
  return "";
});
addEventListener("resize", throttle(() => { if (S.liveOpen) placeLive(); }));
