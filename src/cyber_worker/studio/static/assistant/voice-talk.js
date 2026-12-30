// 语音对话：点一下就能来回说，不用按着；它在说时开口就停下来听。
// 通话条占着输入框的位置，助手窗收起后挪到右下角。听、想、说都在电脑上，这里只管收声音、放声音、画状态。
import { el, PHONE, SCENE, WORKER } from "./core.js";
import { assist, body, input, sendBtn } from "./dom.js";
import { hush } from "./phone/live-audio.js";
import { personaLine } from "./voice.js";

const RATE = 16000, OUT_RATE = 44100;
const LEAD = .06;          // 秒：每轮第一块先攒这么一点，后面接得上
const DUCK = .22;          // 你一出声它就小声，是不是真要插话还没定
const RESUME_MS = 2000;
const REPORT_MS = 120;     // 隔多久报一次放到哪了
const LEAVE_MS = 4000;     // 聊天记录迟迟没画出来：临时气泡最多再留这么久
const KEEP = "cw.talking"; // 换到工作室的另一页接着说（sessionStorage）
const WORDS = { join: "正在接通", hear: "在听", think: "在想", say: "在说" };

const bar = el(`<div class="vt" role="group" aria-label="语音对话" hidden>
  <span class="vt-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span><b aria-live="polite"></b>
  <button class="vt-key" type="button" data-ui="toggle" data-mute aria-pressed="false"></button>
  <button class="vt-key vt-end" type="button" data-command="voice.talk" data-args='{"on":false}' title="挂断" aria-label="挂断">${icon("x")}</button></div>`);
const words = bar.querySelector("b"), muteKey = bar.querySelector("[data-mute]");
export const talkKey = el(`<button class="vt-start" type="button" data-command="voice.talk" data-args='{"on":true}' title="语音对话" aria-label="语音对话">${icon("voice")}</button>`);
const spot = el(`<div class="vt-now"></div>`);  // 还没进聊天记录的这一来一回，跟在聊天末尾

let call = null;  // 正在进行的这一次

// ---------- 画 ----------
function paint() {
  if (!call) return;
  bar.dataset.state = call.muted && call.state === "hear" ? "muted" : call.state;
  words.textContent = bar.dataset.state === "muted" ? "麦克风关着" : call.state === "say" && call.quiet ? "免打扰中，只出字" : WORDS[call.state];
  muteKey.innerHTML = icon(call.muted ? "micOff" : "mic");
  muteKey.title = call.muted ? "打开麦克风" : "关掉麦克风";
  muteKey.setAttribute("aria-label", muteKey.title);
  muteKey.setAttribute("aria-pressed", String(call.muted));
}
function place() {
  if (!call) { bar.hidden = true; bar.remove(); delete document.documentElement.dataset.talking; return; }
  const inside = !assist.hidden;
  document.documentElement.dataset.talking = inside ? "in" : "out";
  if (inside) { if (bar.parentNode !== assist.querySelector(".assist-foot")) assist.querySelector(".assist-foot").append(bar); }
  else if (bar.parentNode !== document.body) document.body.append(bar);
  bar.hidden = false;
}
new MutationObserver(place).observe(assist, { attributes: true, attributeFilter: ["hidden"] });

function bubble(kind, text) {
  let b = spot.querySelector(`.${kind}`);
  if (!text) { b?.remove(); return; }
  if (!b) { b = el(`<div class="${kind}"></div>`); kind === "vt-you" ? spot.prepend(b) : spot.append(b); }
  b.textContent = text;
  if (spot.parentNode !== body || spot.nextElementSibling) body.append(spot);
  body.scrollTop = body.scrollHeight;
}
function clearSpot() { clearTimeout(call?.leaving); spot.replaceChildren(); spot.remove(); }
// 这一轮记进聊天、那件事的卡片出来了：真的画好了，临时的才撤，中间不闪一下
new MutationObserver((list) => {
  if (!spot.isConnected || !list.some((m) => [...m.addedNodes].some((n) => n !== spot && n.nodeType === 1))) return;
  if (spot.dataset.over) clearSpot();
  else if (spot.nextElementSibling) { body.append(spot); body.scrollTop = body.scrollHeight; }  // 上一轮这时才记进来：正在说的这句仍在最后
}).observe(body, { childList: true });
function leave() {
  if (!spot.isConnected) return;
  spot.dataset.over = "1";
  clearTimeout(call.leaving);
  call.leaving = setTimeout(clearSpot, LEAVE_MS);
}
function fresh() { if (spot.dataset.over) { delete spot.dataset.over; clearSpot(); } }

// ---------- 放 ----------
function play(c, buf) {
  const turn = new DataView(buf).getUint32(0, true), pcm = new Int16Array(buf.slice(4));
  if (turn <= c.cut || !pcm.length) return;
  if (turn !== c.turn) { c.turn = turn; c.clips = []; c.given = 0; c.next = 0; }
  const clip = c.ctx.createBuffer(1, pcm.length, OUT_RATE), data = clip.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) data[i] = pcm[i] / 32768;
  const src = c.ctx.createBufferSource(), now = c.ctx.currentTime;
  if (c.next < now) c.next = now + LEAD;
  src.buffer = clip;
  src.connect(c.gain);
  src.start(c.next);
  c.clips.push({ src, at: c.next, from: c.given, len: clip.duration });
  c.next += clip.duration;
  c.given += clip.duration;
}
function heardSoFar(c) {
  const now = c.ctx.currentTime;
  while (c.clips.length > 1 && c.clips[1].at <= now) c.clips.shift();
  const one = c.clips[0];
  return one ? one.from + Math.max(0, Math.min(one.len, now - one.at)) : c.given;
}
function silence(c, turn) {
  c.cut = Math.max(c.cut, turn);
  for (const one of c.clips) { try { one.src.stop(); } catch { /* 还没开始放 */ } }
  c.clips = [];
}
const level = (c, v) => c.gain.gain.setTargetAtTime(v, c.ctx.currentTime, .03);

// ---------- 连 ----------
function got(c, ev) {
  if (ev.type === "ready") { c.quiet = ev.quiet; c.state = "hear"; }
  else if (ev.type === "hearing") { fresh(); c.state = "hear"; }
  else if (ev.type === "heard") { fresh(); bubble("vt-ai", ""); bubble("vt-you", ev.text); spot.classList.toggle("sure", ev.final); }
  else if (ev.type === "thinking") { c.state = "think"; c.news = ev.notice; c.line = ""; if (ev.notice) fresh(); level(c, 1); }
  else if (ev.type === "say") { c.state = "say"; c.line += ev.text; if (!c.news) bubble("vt-ai", c.line); }
  else if (ev.type === "answered") c.quiet && leave();
  else if (ev.type === "listening") { c.state = "hear"; leave(); }
  else if (ev.type === "duck") level(c, ev.on ? DUCK : 1);
  else if (ev.type === "stop") { silence(c, ev.turn); level(c, 1); c.state = "hear"; if (ev.drop) bubble("vt-ai", ""); else leave(); }
  else if (ev.type === "over") { hangUp(); toast(ev.why, "info"); return; }
  paint();
}
function problem(e) {
  if (e.name === "NotAllowedError") return PHONE ? "没让用麦克风：到手机设置里给「赛博打工人」打开麦克风" : "没让用麦克风：点地址栏左边的图标，把麦克风改成允许，再点一次";
  if (e.name === "NotFoundError") return "没找到麦克风，插上耳机或者麦克风再试";
  return e.said || "麦克风打不开，看看是不是别的应用正在用";
}
export async function startTalk() {
  if (call) return "";
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) throw new Error("这个浏览器用不了麦克风，换 Chrome 打开试试");
  const c = call = { state: "join", muted: false, turn: 0, cut: 0, clips: [], given: 0, next: 0, line: "" };
  input.blur();
  paint();
  place();
  hush(true);
  try {
    c.ctx = new AudioContext({ latencyHint: "interactive" });
    c.gain = c.ctx.createGain();
    c.gain.connect(c.ctx.destination);
    c.ears = new AudioContext({ sampleRate: RATE });
    // 回声消除一定要开：它在说时麦克风也开着，不消掉会听见自己
    const [stream] = await Promise.all([
      navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } }),
      c.ears.audioWorklet.addModule("/static/assistant/phone/mic-worklet.js")]);
    if (call !== c) { stream.getTracks().forEach((t) => t.stop()); return ""; }
    c.stream = stream;
    // 不是用户点的（助手自己开的、换页接着说）：浏览器可能不让出声，一直等不到
    await Promise.race([Promise.all([c.ctx.resume(), c.ears.resume()]),
      new Promise((_, no) => setTimeout(() => no(Object.assign(new Error(), { said: "浏览器要你亲手点一下才能出声：点输入框右边的语音对话" })), RESUME_MS))]);
    await connect(c);
    stream.getTracks()[0].addEventListener("ended", () => { if (call === c) { hangUp(); toast("麦克风断开了，插好再点一次", "info"); } });
    c.node = new AudioWorkletNode(c.ears, "mic", { numberOfOutputs: 0 });
    c.node.port.onmessage = (e) => hear(c, e.data);
    c.source = c.ears.createMediaStreamSource(stream);
    c.source.connect(c.node);
    c.report = setInterval(() => {
      if (c.turn > c.cut && c.given && c.ws.readyState === 1) c.ws.send(JSON.stringify({ turn: c.turn, played: +heardSoFar(c).toFixed(2) }));
    }, REPORT_MS);
    try { sessionStorage.setItem(KEEP, "1"); } catch { /* 隐私模式：换页就挂断 */ }
  } catch (e) {
    if (call === c) hangUp();
    throw new Error(problem(e));
  }
  return "接通了";
}
function connect(c) {
  return new Promise((ok, bad) => {
    const ws = c.ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/voice/talk`);
    const lost = Object.assign(new Error(), { said: "没连上电脑，看看工作室还开着没有" });
    ws.binaryType = "arraybuffer";
    ws.onopen = () => ws.send(JSON.stringify({ persona: personaLine() }));
    ws.onmessage = (e) => {
      if (call !== c) return;
      if (typeof e.data !== "string") { play(c, e.data); return; }
      const ev = JSON.parse(e.data);
      if (ev.type === "over") { c.over = true; if (c.state === "join") { bad(Object.assign(new Error(), { said: ev.why })); return; } }
      got(c, ev);
      if (ev.type === "ready") ok();
    };
    ws.onclose = () => {
      bad(lost);
      if (call === c && !c.over && c.state !== "join") { hangUp(); toast("语音对话断开了，再点一次接着说", "info"); }
    };
  });
}
function hear(c, chunk) {
  let sum = 0;
  const pcm = new Int16Array(chunk.length);
  for (let i = 0; i < chunk.length; i++) {
    const x = c.muted ? 0 : Math.max(-1, Math.min(1, chunk[i]));
    sum += x * x;
    pcm[i] = x * 32767;
  }
  if (c.ws.readyState === 1) c.ws.send(pcm.buffer);
  const db = 10 * Math.log10(sum / chunk.length + 1e-12);
  bar.style.setProperty("--loud", Math.max(0, Math.min(1, (db + 52) / 34)).toFixed(2));
}
export function hangUp() {
  const c = call;
  if (!c) return "";
  silence(c, c.turn);
  leave();
  call = null;
  clearInterval(c.report);
  c.stream?.getTracks().forEach((t) => t.stop());
  c.source?.disconnect();
  c.node?.port.postMessage("end");
  if (c.ws) { c.ws.onclose = null; c.ws.close(); }
  c.ctx?.close();
  c.ears?.close();
  hush(false);
  try { sessionStorage.removeItem(KEEP); } catch { /* 隐私模式 */ }
  place();
  return "挂断了";
}
muteKey.addEventListener("click", () => {
  if (!call) return;
  call.muted = !call.muted;
  paint();
});

if (!SCENE && !WORKER) {
  sendBtn.before(talkKey);  // 和话筒挨着，停止键在它们左边
  Commands.on("voice.talk", ({ on }) => (on ? startTalk() : hangUp()));
  input.addEventListener("input", () => { talkKey.hidden = !!input.value.trim(); });
  // 手机锁屏、切到别的应用：麦克风本来就会被收走
  if (PHONE) document.addEventListener("visibilitychange", () => { if (document.hidden) hangUp(); });
  let going = false;
  try { going = !!sessionStorage.getItem(KEEP); } catch { /* 隐私模式 */ }
  if (going && !PHONE) startTalk().catch(() => {});
}
