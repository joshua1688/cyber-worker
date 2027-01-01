// 语音播报：把每一步想法下面那行字念出来，直播窗多大、收没收起都一样。「直播」旁边的开关（讲话的人，正在念时声波会动）；声音、语速在 设置 › 语音播报
import { toYou } from "./chain.js";
import { audible, doing, PHONE, S, SCENE } from "./core.js";
import { live as win } from "./dom.js";
import { gameSay } from "./voice.js";

const RATE = { slow: .85, normal: 1, fast: 1.2 };
const LET_FINISH = 4;  // 秒：下一句好了、这一句还剩这么多以内就让它念完，更长就换
const btn = win.querySelector("[data-voice]");
const said = new Map();  // 每件事念到第几步
const lastSaid = new Map();  // 每件事上一次念的话：连着两步想的一样只念一遍
let audio = null, turn = 0, warned = false;
let latest = null;  // 最近一次的 [run, 状态]：一打开就念正在做的这一步
let wasLit = null;  // 上次看设置时开着没有（null = 页面刚打开）
let blocked = false;  // 页面还没点过，浏览器不让出声
let told = false;  // 提示过要点一下了

const settings = () => (typeof Settings === "undefined" ? null : Settings.data);
const picked = (s) => !!s?.voice_broadcast && s.voice_device !== "phone";  // 电脑这边要不要念：手机有自己的小喇叭（phone/speaker.js）
const on = () => { const s = settings(); return picked(s) && !!s.voice_ready && !s.quiet_now && !PHONE && !SCENE; };
// 浏览器不让出声、这件事没有直播：先静音着念，点一下页面、打开直播窗就能接着听到。录像里的声音由后台自己放
const mute = () => blocked || !audible();

function draw() {
  const s = settings();
  btn.hidden = !s?.voice_supported || PHONE || SCENE;
  if (btn.hidden) return;
  const open = s.voice_ready && picked(s);
  btn.innerHTML = icon(open ? "speech" : "speech-off");
  btn.classList.toggle("on", open);
  btn.setAttribute("aria-pressed", String(!!open));
  // 组件没下载：点了去下载那一行
  btn.dataset.command = s.voice_ready ? "voice.device" : "page.open";
  btn.dataset.args = JSON.stringify(s.voice_ready ? { device: "computer", mode: open ? "off" : "on" } : { page: "settings", section: "models", feature: "voice" });
  btn.title = !s.voice_ready ? "语音播报：要先下载" : !open ? "把想法念出来" : s.quiet_now ? `免打扰中，${s.quiet_to} 恢复声音` : "不念了";
  btn.setAttribute("aria-label", btn.title);
}

export function hush() {
  turn++;
  if (audio) { audio.pause(); URL.revokeObjectURL(audio.src); audio = null; }
}

// 桌面应用、浏览器可能都开着直播窗：每一步只有一个页面念，先要到的念。正在看的先去要；出不了声的最后
const RANK = { focused: 0, seen: 150, hidden: 400, mute: 700 };  // 毫秒：晚多久去要
const rank = () => RANK[mute() ? "mute" : document.hidden ? "hidden" : document.hasFocus() ? "focused" : "seen"];

const ended = (a) => new Promise((ok) => { a.onended = ok; a.onpause = ok; a.onerror = ok; });

async function say(text, step) {
  const no = ++turn;
  const wait = rank();
  if (wait) await new Promise((ok) => setTimeout(ok, wait));
  if (no !== turn) return;
  const r = await fetch("/api/voice/say", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, step }) }).catch(() => null);
  if (r?.status === 409 && !warned) { warned = true; toast((await r.json()).detail, true); }
  if (r?.headers.has("X-Voice-Elsewhere") && no === turn) return hush();  // 别的页面在念：这边停下，不叠着
  if (r?.status !== 200 || no !== turn) return;
  const next = document.createElement("video");  // 不用 Audio：没点过的页面，浏览器只让静音的 video 自己放
  next.src = URL.createObjectURL(await r.blob());
  next.playbackRate = RATE[settings()?.voice_speed] || 1;
  const now = audio;
  if (now && !now.paused && !now.ended) {
    if ((now.duration - now.currentTime) / now.playbackRate <= LET_FINISH) await ended(now);
    else now.pause();
  }
  if (no !== turn || !on()) return;
  if (now) URL.revokeObjectURL(now.src);
  audio = next;
  next.addEventListener("playing", glow);
  for (const over of ["pause", "ended", "error"]) next.addEventListener(over, () => { if (audio === next || !audio) btn.classList.remove("speaking"); });
  next.muted = mute();
  next.play().catch((e) => {
    if (e.name !== "NotAllowedError" || audio !== next) return;
    blocked = next.muted = true;
    if (audible() && !told) { told = true; toast("浏览器刷新后不让自动出声：在页面上随便点一下，就能听到语音播报"); }
    next.play().catch(() => {});
  });
}

function glow() { btn.classList.toggle("speaking", !!audio && !audio.paused && !audio.muted); }

// 直播窗开了、收了，或者页面点过了：正在念的这一句跟着出声、静音
function hear() {
  if (!audio || audio.muted === mute()) return;
  if (!audio.muted && latest && !doing(latest[1]) && latest[1].status !== "stopped") return;  // 事情做完、直播窗收起了：最后这句念完
  audio.muted = mute();
  glow();
}

const lit = () => { const s = settings(); return picked(s) && !!s.voice_ready && !s.quiet_now; };

function sayStep(run, d) {
  const n = d.steps.length;
  const text = toYou((gameSay(d, n - 1, d.steps[n - 1]) || "").replace(/^⟲ /, "")).trim();
  if (!text) return;
  said.set(run.id, n);
  if (text === lastSaid.get(run.id)) return;
  lastSaid.set(run.id, text);
  say(text, `${run.id}:${n}`);
}

export function readAloud(run, d) {
  latest = [run, d];
  hear();
  const n = d.steps?.length || 0;
  if (!said.has(run.id)) said.set(run.id, n > 1 ? n : 0);  // 中途接上的：以前的步骤不补念
  if (!on() || d.status === "stopped") { if (audio) hush(); if (n) said.set(run.id, n); return; }
  if (!doing(d)) return;
  if (n <= said.get(run.id)) return;
  sayStep(run, d);
}

document.addEventListener("pointerdown", () => { blocked = false; hear(); }, true);
new MutationObserver(hear).observe(win, { attributes: true, attributeFilter: ["hidden"] });
document.addEventListener("settings", () => {
  draw();
  const now = lit(), opened = now && wasLit === false;
  if (settings()) wasLit = now;
  if (!on()) return hush();
  if (!opened || !latest || !doing(latest[1]) || !latest[1].steps?.length) return;
  lastSaid.delete(latest[0].id);  // 关之前念过也再念一遍：让人马上知道打开了
  sayStep(...latest);
});
draw();
