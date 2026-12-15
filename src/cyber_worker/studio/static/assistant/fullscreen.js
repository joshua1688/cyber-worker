// 全屏看：铺满屏幕的画面、底下的输入栏、推出聊天窗
import { watchCover } from "./bubbles.js";
import { cap, renderCap } from "./caption.js";
import { start, syncSend } from "./composer.js";
import { COVER, S, SCENE } from "./core.js";
import { body, canvas, fsBar, fsInput, fsSend, input } from "./dom.js";
import { keepOpen, saveView, sync } from "./window.js";
import { stopBody } from "./workers.js";

// ---------- 全屏 ----------
export const fsAva = fsBar.querySelector(".fs-ava");
export const DRAFT_KEY = "cw.cover.draft";
export async function goFull() {
  if (!COVER && /Mac/.test(navigator.platform)) {
    const storage = {};
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k.startsWith("cw.")) storage[k] = localStorage.getItem(k);
      }
    } catch { /* 读不到：全屏窗口里用默认 */ }
    storage[DRAFT_KEY] = input.value;  // 没打完的字带过去
    try {
      const r = await fetch("/api/assistant/cover", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ storage }) });
      if (r.ok && (await r.json()).ok) { input.value = ""; S.covered = true; watchCover(); return; }  // 全屏窗口盖在上面：这一页不打字、不出声
    } catch { /* 开不了：用浏览器的全屏 */ }
  }
  setFull(true);
}
export function setFull(on) {
  if (COVER && !on) { window.webkit?.messageHandlers?.cover?.postMessage("close"); return; }  // 关掉全屏窗口，回到浏览器
  if (on === S.full) return;
  S.full = on;
  S.chat = false;
  if (on) {
    cap.shown = false;  // 进全屏时字幕上已经有的那句不再从头打
    S.liveOpen = true;
    S.liveClosedByUser = false;
    saveView();
    fsInput.value = input.value;  // 没打完的字带过去
    input.value = "";
    if (!COVER && !SCENE) document.documentElement.requestFullscreen?.().catch(() => { /* 浏览器不让：照样铺满这一页 */ });
  } else {  // 退出全屏回到全屏之前的大小（并排还是居中），像看视频那样
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
    input.value = fsInput.value || input.value;
    fsInput.value = "";
    S.open = true;  // 退出后接着在聊天窗里说话
    S.openedAt = Date.now();
    keepOpen(true);
  }
  sync();
  renderCap();
  (on ? fsInput : input).focus();  // 全屏时在底下的输入框，退出后在聊天窗的输入框，打字不用先点
}
// 聊天窗从右边推出来，画面往左让；收回时画面再铺满
export function setChat(on) {
  if (!S.full || on === S.chat) return;
  S.chat = on;
  if (on) {
    S.open = true; S.openedAt = Date.now();
    // 聊天拉出来了：头像上冒着的「思考中」、回话和你那句的气泡都收起（接下来的回话在聊天窗里）
    Greet.unthink(); Greet.hush();
    document.querySelectorAll(".assist-mine").forEach((n) => n.remove());
  }
  sync();
  renderCap();
  if (on) { body.scrollTop = body.scrollHeight; input.focus(); } else fsInput.focus();
}
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && S.full) setFull(false); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && S.full) setFull(false); });
canvas.addEventListener("click", () => setChat(false));
// 双击画面切换大小，像看视频：全屏时退回原来的大小，不是全屏就进全屏
canvas.addEventListener("dblclick", (e) => {
  if (SCENE) return;
  e.preventDefault();
  if (S.full) setFull(false); else goFull();
});
fsBar.querySelector(".fs-chat").addEventListener("click", () => setChat(true));
fsBar.addEventListener("submit", (e) => {
  e.preventDefault();
  if (SCENE) return;
  const text = fsInput.value.trim();
  if (!text) {
    if (fsSend.dataset.kind === "stop") { fsSend.disabled = true; fetch("/api/assistant/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: stopBody() }).catch(() => {}); }
    return;
  }
  fsInput.value = "";
  syncSend();
  start(text);
});
// 全屏窗口（盖住整个屏幕的那个）里打开：直接全屏，带上浏览器里没发的字
export function startCover() {
  if (COVER) {
    setFull(true);
    try { fsInput.value = localStorage.getItem(DRAFT_KEY) || ""; localStorage.removeItem(DRAFT_KEY); } catch { /* 没有就算了 */ }
    syncSend();
  }
}
