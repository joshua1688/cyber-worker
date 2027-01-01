// 设置 › 语音播报：开关、语速、挑声音。settings.js 打开设置时 import 进来，init 给它画页面要用的几样。
const SPEEDS = [["slow", "慢", .85], ["normal", "正常", 1], ["fast", "快", 1.2]];
const DEVICES = [["computer", "电脑", "computer"], ["phone", "手机", "phone"], ["all", "电脑和手机", "devices"]];  // 值、提示文字、图标
let ctx = null;      // { dlg, update, showing, render, download, justGot }
let cast = null;     // { featured, voices }（GET /api/voice）
const opened = new Set();  // 点开了「更多」的那几组（女 / 男）
let playing = "", sound = null;
let speed = 1;

function card(v, chosen) {
  const on = v.name === chosen, now = v.name === playing;
  return `<div class="vc-card ${on ? "on" : ""}">
    <button type="button" class="vc-play" data-ui="view" data-voice-try="${v.name}" title="${now ? "停下" : "试听"}" aria-label="${now ? "停下" : "试听"}${v.name}">${icon(now ? "pause" : "play")}</button>
    <button type="button" class="vc-pick" data-command="setting.set" data-args='{"key":"voice_name","value":"${v.name}"}' role="radio" aria-checked="${on}"><b>${v.name}</b><small>${v.style}</small></button>${on ? icon("check") : ""}</div>`;
}

function group(title, sex, data) {
  const all = opened.has(sex);
  const rows = cast.voices.filter((v, i) => v.sex === sex && (all || i < cast.featured || v.name === data.voice_name));
  return `<div class="vc-sex"><span>${title}</span><button type="button" class="vc-more" data-ui="toggle" data-voice-all="${sex}" aria-expanded="${all}" aria-label="${all ? "收起" : "更多"}${title}">${all ? "收起" : "更多"}${icon("chevron")}</button></div><div class="vc-grid" role="radiogroup" aria-label="${title}">${rows.map((v) => card(v, data.voice_name)).join("")}</div>`;
}

export function view(data, row, sw) {
  speed = SPEEDS.find((x) => x[0] === data.voice_speed)?.[2] || 1;
  if (!data.voice_supported) return `<div class="set-group"><p class="muted">这台电脑暂时用不了语音播报：要 Apple 芯片的 Mac，系统 macOS 15 或更新。</p></div>`;
  const about = "助手直播干活时，把它每一步的想法念出来";
  if (!data.voice_ready) return `<div class="vc-need">${icon("speech")}<b>还没下载语音播报</b><small>${about}</small>
    <button type="button" class="btn primary" data-ui="nav" data-voice-get>${icon("download")}去下载</button></div>`;  // 没下载：只有这一个提示，下好了才有开关、语速、声音
  const seg = `<span class="seg" role="group" aria-label="语速">${SPEEDS.map(([v, name]) => `<button type="button" class="${data.voice_speed === v ? "on" : ""}" data-command="setting.set" data-args='{"key":"voice_speed","value":"${v}"}' aria-pressed="${data.voice_speed === v}">${name}</button>`).join("")}</span>`;
  const where = `<span class="seg seg-icons" role="group" aria-label="播报设备">${DEVICES.map(([v, name, ic]) => `<button type="button" class="${data.voice_device === v ? "on" : ""}" data-command="setting.set" data-args='{"key":"voice_device","value":"${v}"}' data-tip="${name}" aria-label="${name}" aria-pressed="${data.voice_device === v}">${icon(ic)}</button>`).join("")}</span>`;
  const main = row("语音播报", data.quiet_now && data.voice_broadcast ? `<span class="qh-on">免打扰中，${data.quiet_to} 恢复声音</span>` : about, sw("voice_broadcast"));
  return `<div class="set-group">${main}${row("播报设备", "", where)}${row("语速", "", seg)}</div>
    <div class="set-group"><div class="set-group-head"><b>声音</b></div>
      ${cast ? group("男声", "男", data) + group("女声", "女", data) : `<p class="muted">正在读取…</p>`}
    </div>`;
}

function stop() {
  sound?.pause();
  sound = null;
  playing = "";
}

function tryOut(name) {
  const again = playing === name;
  stop();
  if (!again) {
    playing = name;
    const a = sound = new Audio(`/static/voices/${encodeURIComponent(name)}.m4a`);
    a.playbackRate = speed;
    const over = () => { if (sound === a) { stop(); if (ctx.showing()) ctx.render(); } };
    a.onended = over;
    a.play().catch(() => { if (sound === a) toast("没放出来，再点一次试试", true); over(); });
  }
  ctx.render();
}

export async function load() {
  await Settings.load();  // 组件可能刚下好、刚删掉
  if (ctx.justGot()) await ctx.update({ voice_broadcast: true });  // 刚下好、第一次回到这一栏：直接打开，不用再点开关
  cast ||= await api("GET", "/api/voice").catch(() => null);
  if (ctx.showing()) ctx.render();
}

export function init(given) {
  ctx = given;
  ctx.dlg.addEventListener("click", (e) => {
    const hit = (sel) => e.target.closest(sel);
    if (playing && hit("[data-sec]")) return stop();
    if (hit("[data-voice-try]")) return tryOut(hit("[data-voice-try]").dataset.voiceTry);
    const more = hit("[data-voice-all]")?.dataset.voiceAll;
    if (more) { opened.has(more) ? opened.delete(more) : opened.add(more); return ctx.render(); }
    if (hit("[data-voice-get]")) { stop(); ctx.download(); }
  });
  ctx.dlg.addEventListener("close", stop);
  return { view, load };
}
