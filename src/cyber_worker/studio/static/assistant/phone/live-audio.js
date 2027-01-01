// 手机看直播时的声音：电脑把助手那块屏上的声音（程序放的、操作音效）一小段一小段发过来，接着往下放
import { speaker } from "./speaker.js";

const RATE = 48000;
const LEAD = .15;     // 秒：先攒这么多再放，网络抖一下不断音
const LAG_MAX = .6;   // 攒得比这还多（网络卡过一阵）：丢掉旧的，跟上画面
let ctx = null, gain = null, ws = null, on = false, quiet = false, next = 0, retry = 0;

function play(buf) {
  const pcm = new Int16Array(buf), n = pcm.length >> 1;
  if (!n || !ctx || ctx.state !== "running") return;
  const ahead = next - ctx.currentTime;
  if (ahead > LAG_MAX) return;
  if (ahead < 0) next = ctx.currentTime + LEAD;  // 断过（安静了一会儿）：重新攒一点
  const clip = ctx.createBuffer(2, n, RATE);
  for (const ch of [0, 1]) {
    const out = clip.getChannelData(ch);
    for (let i = 0; i < n; i++) out[i] = pcm[i * 2 + ch] / 32768;
  }
  const src = ctx.createBufferSource();
  src.buffer = clip;
  src.connect(gain);
  src.start(next);
  next += n / RATE;
}
// 正在念时小喇叭的声波跟着动：等那段声音真放到了再动、再停；没出声就不动，和电脑上一样
let saying = false, glowing = 0;
const glow = () => speaker.classList.toggle("speaking", saying && !quiet && !quietNow() && ctx?.state === "running");
function speak(yes) {
  clearTimeout(glowing);
  glowing = setTimeout(() => { saying = yes; glow(); }, Math.max(0, ctx ? next - ctx.currentTime : 0) * 1000);
}
function still() { clearTimeout(glowing); saying = false; glow(); }
function level() { if (gain) gain.gain.value = quiet || quietNow() ? 0 : 1; glow(); }
function connect() {
  clearTimeout(retry);
  if (!on || ws || document.hidden) return;
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/assistant/audio`);
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => { if (typeof e.data === "string") speak(JSON.parse(e.data).speaking); else play(e.data); };
  ws.onclose = () => { ws = null; still(); if (on) retry = setTimeout(connect, 1000); };
}
function cut() {
  clearTimeout(retry);
  still();
  if (ws) { ws.onclose = null; ws.close(); ws = null; }
}
export function listenLive() {  // 点开直播时叫：有这一下点击，浏览器才让出声
  on = true;
  ctx ??= new AudioContext({ sampleRate: RATE });
  if (!gain) { gain = ctx.createGain(); gain.connect(ctx.destination); }
  level();
  next = 0;
  ctx.resume().catch(() => {});
  connect();
}
export function leaveLive() {
  on = false;
  cut();
  ctx?.suspend().catch(() => {});
}
export function hush(yes) {  // 按住说话时先不出声
  quiet = yes;
  level();
}
document.addEventListener("settings", level);  // 夜间免打扰到点、结束
document.addEventListener("visibilitychange", () => { if (document.hidden) cut(); else connect(); });
