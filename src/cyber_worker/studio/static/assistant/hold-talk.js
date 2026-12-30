// 按住说话（语音打字）：页面只录音，声音交给工作室认（项目自带的语音识别），认出来的字放进输入框，看一眼再发。手机、电脑同一套
import { syncSend } from "./composer.js";
import { el, PHONE, S } from "./core.js";
import { assist, fsBar, fsInput, fsSend, input, sendBtn } from "./dom.js";
import { hush } from "./phone/live-audio.js";
import { liquid } from "./phone/liquid.js";
import { shell } from "./phone/shell.js";

const RATE = 16000;
const HOLD_MS = PHONE ? 530 : 250;  // 从按下算起，到「可以说了」：手机上和输入法长按空格一样，还震一下；鼠标不会误碰，短一点
const MAX_MS = 115000;      // 电脑一次最多收两分钟
const CANCEL_UP = 70;       // 往上滑（拖）这么多：松开就不要了
const QUIET_DB = -52, LOUD_DB = -18;  // 水球：比前一个轻就不动（安静屋里的底噪在 -58 以下），到后一个伸到头
const FADE_MS = 260;        // 淡出，和 css 里的一样

const box = el(`<div class="hold-talk" data-state=""><span class="orb"><canvas></canvas></span><b></b><small></small></div>`);
const words = box.querySelector("b"), tip = box.querySelector("small");
// 能说话的两处：聊天页的输入框、直播页底下那条。球和提示跟着正在按的那处走
const CHAT = { host: assist.querySelector(".assist-foot"), btn: sendBtn, input }, LIVE = { host: fsBar, btn: fsSend, input: fsInput };
let at = CHAT;
let ball = null, hiding = 0;
let now = null;  // 正在按着的这一次

export const canTalk = () => !!(navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode);

function show(state, text = "", more = "") {
  clearTimeout(hiding);
  at.host.dataset.talk = box.dataset.state = state;
  if (!state) { hiding = setTimeout(() => ball?.stop(), FADE_MS); return; }  // 字留着，跟着一起淡出
  words.textContent = text;
  tip.textContent = more;
  if (ball?.lost) { ball.stop(); ball = null; box.querySelector("canvas").replaceWith(document.createElement("canvas")); }
  ball ??= liquid(box.querySelector("canvas"), (v) => box.style.setProperty("--loud", v.toFixed(2)));
  if (!ball) return;
  ball.state = state === "wait" ? "on" : state;
  ball.start();
}

// 录音要的东西先备好、一直留着（不碰麦克风）：按下时只剩打开麦克风这一步
let mic = null;
function prepare() {
  mic ??= (async () => {
    const ctx = new AudioContext({ sampleRate: RATE });
    await ctx.audioWorklet.addModule("/static/assistant/phone/mic-worklet.js");
    if (!now) ctx.suspend().catch(() => {});
    return ctx;
  })().catch((e) => { mic = null; throw e; });  // 没备成：下次按下再备
  return mic;
}

async function begin(where, { pointerId: id, clientY: y, timeStamp }) {
  if (at !== where) { at = where; at.host.append(box); }
  hush(true);  // 直播的声音先停，别录进去
  const one = now = { id, y, parts: [], cancel: false, up: false };
  show("wait");
  try {
    const ready = prepare();
    ready.then((ctx) => ctx.resume()).catch(() => {});  // 和开麦克风同时进行；出错在下面 await 时报
    // 不开回声消除：手机上它让麦克风晚开约 0.4 秒，而按住时直播的声音已经停了，没有回声
    one.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true } });
    if (one.up) throw new Error("released");  // 等授权、开麦克风的工夫已经松手了
    const ctx = await ready;
    await ctx.resume();
    one.node = new AudioWorkletNode(ctx, "mic", { numberOfOutputs: 0 });
    one.node.port.onmessage = (e) => hear(one, e.data);
    one.source = ctx.createMediaStreamSource(one.stream);
    one.source.connect(one.node);
    // 到点才震；麦克风开得慢就等它开好（震了就是能说了，早震会丢开头几个字）
    await new Promise((done) => setTimeout(done, HOLD_MS - (performance.now() - timeStamp)));
    if (one.up) throw new Error("released");
    one.started = performance.now();
    shell?.buzzTalk ? shell.buzzTalk() : shell?.buzz?.();  // 震一下：可以说了（旧版 App 没有 buzzTalk）
    one.timer = setTimeout(() => finish(one), MAX_MS);
    hint(one);
  } catch (e) {
    close(one);
    if (now === one) { now = null; show(""); }
    if (one.up) { if (!one.cancel) toast("可以了，按住说话，说完松开", "info"); }
    else toast(e.name === "NotAllowedError" ? PHONE ? "没让用麦克风：到手机设置里给「赛博打工人」打开麦克风" : "没让用麦克风：在浏览器或系统的隐私设置里允许使用麦克风" : "麦克风打不开，看看接好没有、是不是别的应用正在用", true);
  }
}
const hint = (one) => one.cancel ? show("cancel", "松开就不要了") : show("on", "正在听", PHONE ? "松开填进输入框 · 上滑取消" : "松开填进输入框 · 往上拖取消");

function hear(one, chunk) {
  one.parts.push(chunk);
  let sum = 0;
  for (const x of chunk) sum += x * x;
  // 按分贝算，和耳朵听到的大小一致：照振幅算的话，正常说话只有大喊的几分之一，几乎看不出动
  const db = 10 * Math.log10(sum / chunk.length + 1e-12);
  if (one === now) ball?.listen(Math.max(0, Math.min(1, (db - QUIET_DB) / (LOUD_DB - QUIET_DB))));
}

function close(one) {
  clearTimeout(one.timer);
  one.stream?.getTracks().forEach((t) => t.stop());
  one.source?.disconnect();
  if (one.node) { one.node.port.onmessage = null; one.node.port.postMessage("end"); }
  if (now && now !== one) return;  // 已经又按下了一次：那一次还在用
  hush(false);
  mic?.then((ctx) => { if (!now) return ctx.suspend(); }).catch(() => {});
}

function finish(one) {
  if (one.up) return;
  one.up = true;
  now = null;
  if (!one.started) return show("");  // 还没开好就松手了：begin 那边关麦克风
  close(one);
  if (one.cancel) return show("");
  send(one);
}

async function send(one) {
  show("read", "正在认…");
  const n = one.parts.reduce((a, p) => a + p.length, 0), pcm = new DataView(new ArrayBuffer(n * 2));
  let k = 0;
  for (const p of one.parts) for (const x of p) { pcm.setInt16(k, Math.max(-1, Math.min(1, x)) * 32767, true); k += 2; }
  try {
    const r = await fetch("/api/phone/speech", { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: pcm.buffer });
    const got = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(got.detail || "没认出来，再说一次");
    if (!got.text) return toast("没听清，再说一次", "info");
    const box = !S.full ? input : fsInput;  // 认字的工夫换了页：填进现在看得见的那个框
    box.value += got.text;
    box.dispatchEvent(new Event("input"));
    box.scrollLeft = box.scrollWidth;
  } catch (e) {
    toast(e instanceof TypeError ? PHONE ? "没传过去，看看电脑还连着没有" : "没传过去，看看工作室还开着没有" : e.message, true);
  } finally {
    if (!now) show("");
    syncSend();
  }
}

export function setupTalk() {
  if (!canTalk()) return;
  S.canTalk = true;
  at.host.append(box);
  [CHAT, LIVE].forEach(bind);
  if (PHONE) prepare().catch(() => {});  // 电脑上等鼠标移到话筒上再备：不说话的人不用白开
  document.addEventListener("visibilitychange", () => { if (document.hidden && now) { now.cancel = true; finish(now); } });
  syncSend();
}
function bind(where) {
  const { btn } = where;
  btn.addEventListener("pointerenter", () => { if (btn.dataset.kind === "mic") prepare().catch(() => {}); });
  btn.addEventListener("pointerdown", (e) => {
    if (btn.dataset.kind !== "mic" || now || box.dataset.state) return;
    e.preventDefault();
    btn.setPointerCapture(e.pointerId);
    begin(where, e);
  });
  btn.addEventListener("pointermove", (e) => {
    if (!now || e.pointerId !== now.id) return;
    const cancel = now.y - e.clientY > CANCEL_UP;
    if (cancel !== now.cancel) { now.cancel = cancel; if (now.started) hint(now); }
  });
  btn.addEventListener("pointerup", (e) => { if (now?.id === e.pointerId) finish(now); });
  btn.addEventListener("pointercancel", (e) => { if (now?.id === e.pointerId) { now.cancel = true; finish(now); } });
  // 不拦的话，按久了网页视图当成长按选字，手指被它拿走（pointercancel），录音半路断掉
  btn.addEventListener("touchstart", (e) => { if (btn.dataset.kind === "mic") e.preventDefault(); }, { passive: false });
  btn.addEventListener("contextmenu", (e) => e.preventDefault());
}
