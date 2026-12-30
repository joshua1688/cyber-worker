// 播放器的触屏手势：左右滑调进度（松手才跳），右半边上下滑调音量、左半边调亮度，双击暂停 / 播放，按住倍速。
// 先滑够 SLOP 才认方向，认了就不再换；第二根手指按下来或被系统手势打断，进度不跳
import { shell } from "./shell.js";

const SLOP = 12, EDGE = 24;              // 全屏时贴边 EDGE 内是系统手势（返回、通知栏）的地方，不接
const HOLD_MS = 500, DOUBLE_MS = 260;
const FAST = 2;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));

// 从左滑到右是多少秒：短片整条，长片按比例放大，最少 90 秒
export const seekSpan = (duration) => Math.min(duration, Math.max(90, duration * .1));

// 系统音量归壳子管；没有壳子（手机浏览器、旧版 App）调播放器自己的音量
const volumeOf = (video) => (shell?.setVolume
  ? { get: () => shell.volume(), set: (x) => shell.setVolume(x) }
  : { get: () => video.volume, set: (x) => { video.volume = x; } });
const brightness = shell?.setBrightness ? { get: () => shell.brightness(), set: (x) => shell.setBrightness(x) } : null;

export function playerGestures(stage, video, { seeking, seek, single, double, hud }) {
  const volume = volumeOf(video);
  const onBar = (e) => e.target.closest(".ph-bar :is(button, label, .menu), .vid-resume button");  // 按钮之间和上面的渐变算画面
  let g = null, hold = 0, tap = 0, dragged = false;

  const end = (commit) => {
    if (!g) return;
    clearTimeout(hold);
    if (g.mode === "seek") { seeking(null); if (commit) seek(g.to); }
    if (g.mode === "fast") video.playbackRate = g.rate;
    if (g.mode) hud(null);
    g = null;
  };
  const begin = (dx, dy) => {
    clearTimeout(hold);
    dragged = true;
    g.x += dx; g.y += dy;  // 从认出方向的地方算起，不突然跳一截
    if (Math.abs(dx) > Math.abs(dy)) {
      if (!video.duration) { g = null; return; }
      g.mode = "seek";
      g.from = g.to = video.currentTime;
      return;
    }
    const r = stage.getBoundingClientRect();
    g.mode = brightness && g.x < r.left + r.width / 2 ? "brightness" : "volume";
    g.from = g.mode === "volume" && video.muted ? 0 : (g.mode === "volume" ? volume : brightness).get();
  };

  stage.addEventListener("pointerdown", (e) => {
    if (!e.isPrimary) return end(false);
    dragged = false;
    if (onBar(e) || e.button) return;
    if (document.fullscreenElement && (Math.min(e.clientX, innerWidth - e.clientX) < EDGE || Math.min(e.clientY, innerHeight - e.clientY) < EDGE)) return;
    g = { id: e.pointerId, x: e.clientX, y: e.clientY, mode: "" };
    stage.setPointerCapture(e.pointerId);
    hold = setTimeout(() => {
      if (!g || g.mode || video.paused) return;
      dragged = true;
      g.mode = "fast";
      g.rate = video.playbackRate;
      video.playbackRate = g.rate < FAST ? FAST : FAST + 1;
      hud({ text: `${video.playbackRate}× 快进中` });
    }, HOLD_MS);
  });
  stage.addEventListener("pointermove", (e) => {
    if (!g || e.pointerId !== g.id || g.mode === "fast") return;
    const dx = e.clientX - g.x, dy = e.clientY - g.y, r = stage.getBoundingClientRect();
    if (!g.mode) { if (Math.hypot(dx, dy) >= SLOP) begin(dx, dy); return; }
    if (g.mode === "seek") {
      g.to = clamp(g.from + dx / r.width * seekSpan(video.duration), 0, video.duration);
      seeking(g.to, g.to - g.from);
      return;
    }
    const x = clamp(g.from - dy / r.height);
    if (g.mode === "volume") {
      volume.set(x);
      if (video.muted && x > 0) video.muted = false;
      hud({ icon: x ? "volume-solid" : "volume-off-solid", level: x });
    } else {
      brightness.set(x);
      hud({ icon: "sun", level: x });
    }
  });
  stage.addEventListener("pointerup", (e) => { if (e.pointerId === g?.id) end(true); });
  stage.addEventListener("pointercancel", (e) => { if (e.pointerId === g?.id) end(false); });
  stage.addEventListener("contextmenu", (e) => e.preventDefault());  // 按住是倍速，不弹系统菜单

  return {
    // 点了画面（控制条以外）：等一下看是不是双击；滑完、按完松手带出来的那一下不算
    tapped() {
      if (dragged) return;
      if (tap) { clearTimeout(tap); tap = 0; double(); return; }
      tap = setTimeout(() => { tap = 0; single(); }, DOUBLE_MS);
    },
    stop() {
      end(false);
      clearTimeout(tap);
      shell?.setBrightness?.(-1);  // 亮度还给系统
    },
  };
}
